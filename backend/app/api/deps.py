"""FastAPI dependencies shared by routers."""

from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Annotated

from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.errors import ForbiddenError, UnauthenticatedError
from app.core.security import AccessTokenClaims, InvalidTokenError, decode_access_token
from app.db.session import Database, set_rls_user
from app.models import User
from app.observability.context import request_id_var
from app.repositories.audit import RequestMeta
from app.security.rate_limit import RateLimiter
from app.services.auth import AuthService
from app.storage.base import ObjectStore


def get_database(request: Request) -> Database:
    db: Database = request.app.state.db
    return db


def get_settings_dep(request: Request) -> Settings:
    settings: Settings = request.app.state.settings
    return settings


def get_store(request: Request) -> ObjectStore:
    store: ObjectStore = request.app.state.object_store
    return store


StoreDep = Annotated[ObjectStore, Depends(get_store)]


def get_limiter(request: Request) -> RateLimiter:
    limiter: RateLimiter = request.app.state.rate_limiter
    return limiter


async def get_session(request: Request) -> AsyncIterator[AsyncSession]:
    """Unit of work: one transaction per request, committed only if the handler succeeds."""
    async with get_database(request).sessionmaker() as session:
        try:
            yield session
            await session.commit()
        except BaseException:
            await session.rollback()
            raise


def get_request_meta(request: Request) -> RequestMeta:
    return RequestMeta(
        ip=request.client.host if request.client else None,
        user_agent=request.headers.get("user-agent"),
        request_id=request_id_var.get(),
    )


# scope="function": commit happens before the response is sent, so a client never sees a
# success response for work that is not yet durable.
SessionDep = Annotated[AsyncSession, Depends(get_session, scope="function")]
SettingsDep = Annotated[Settings, Depends(get_settings_dep)]
MetaDep = Annotated[RequestMeta, Depends(get_request_meta)]


def get_auth_service(
    session: SessionDep,
    settings: SettingsDep,
    limiter: Annotated[RateLimiter, Depends(get_limiter)],
) -> AuthService:
    return AuthService(session, settings, limiter)


AuthServiceDep = Annotated[AuthService, Depends(get_auth_service)]

_bearer = HTTPBearer(auto_error=False, description="Access token from /auth/login")


@dataclass(frozen=True, slots=True)
class CurrentUser:
    user: User
    claims: AccessTokenClaims


async def get_current(
    service: AuthServiceDep,
    settings: SettingsDep,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> CurrentUser:
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise UnauthenticatedError("Authentication required.")
    try:
        claims = decode_access_token(settings, credentials.credentials)
    except InvalidTokenError as exc:
        raise UnauthenticatedError("Access token is invalid or expired.") from exc
    user = await service.authenticate(claims)
    set_rls_user(service.session, user.id)
    # The current transaction already began, so apply the setting to it as well.
    await service.session.execute(
        text("SELECT set_config('app.user_id', :uid, true)"), {"uid": str(user.id)}
    )
    return CurrentUser(user=user, claims=claims)


CurrentDep = Annotated[CurrentUser, Depends(get_current)]


def require_xhr(request: Request) -> None:
    """CSRF defence for cookie-authenticated endpoints: browsers can't send this header
    cross-site without a CORS preflight, which our CORS policy only allows for our origin."""
    if request.headers.get("x-requested-with") != "XMLHttpRequest":
        raise ForbiddenError("Missing X-Requested-With header.")
