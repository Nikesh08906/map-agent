"""Authentication endpoints. Access tokens go in the response body (kept in memory by the
client); the refresh token only ever travels in an httpOnly, Secure, SameSite=Strict cookie."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Request, Response, status

from app.api.deps import AuthServiceDep, CurrentDep, MetaDep, SettingsDep, require_xhr
from app.core.config import Settings
from app.schemas.auth import LoginIn, LoginOut, RegisterIn, SessionOut, TokenOut, UserOut
from app.services.auth import IssuedTokens

router = APIRouter(prefix="/auth", tags=["auth"])
COOKIE_PATH = "/api/v1/auth"


def _set_refresh_cookie(response: Response, settings: Settings, tokens: IssuedTokens) -> None:
    response.set_cookie(
        settings.refresh_cookie_name,
        tokens.refresh_token,
        max_age=tokens.refresh_expires_in,
        path=COOKIE_PATH,
        httponly=True,
        secure=settings.refresh_cookie_secure,
        samesite="strict",
    )


def _clear_refresh_cookie(response: Response, settings: Settings) -> None:
    response.delete_cookie(
        settings.refresh_cookie_name,
        path=COOKIE_PATH,
        httponly=True,
        secure=settings.refresh_cookie_secure,
        samesite="strict",
    )


@router.post("/register", status_code=status.HTTP_201_CREATED, response_model=UserOut)
async def register(body: RegisterIn, service: AuthServiceDep, meta: MetaDep) -> UserOut:
    user = await service.register(
        email=body.email, password=body.password, display_name=body.display_name, meta=meta
    )
    return UserOut.model_validate(user)


@router.post("/login", response_model=LoginOut)
async def login(
    body: LoginIn, response: Response, service: AuthServiceDep, settings: SettingsDep, meta: MetaDep
) -> LoginOut:
    tokens = await service.login(email=body.email, password=body.password, meta=meta)
    _set_refresh_cookie(response, settings, tokens)
    response.headers["Cache-Control"] = "no-store"
    return LoginOut(
        access_token=tokens.access_token,
        expires_in=tokens.expires_in,
        user=UserOut.model_validate(tokens.user),
    )


@router.post("/refresh", response_model=TokenOut, dependencies=[Depends(require_xhr)])
async def refresh(
    request: Request,
    response: Response,
    service: AuthServiceDep,
    settings: SettingsDep,
    meta: MetaDep,
) -> TokenOut:
    token = request.cookies.get(settings.refresh_cookie_name)
    tokens = await service.refresh(refresh_token=token, meta=meta)
    _set_refresh_cookie(response, settings, tokens)
    response.headers["Cache-Control"] = "no-store"
    return TokenOut(access_token=tokens.access_token, expires_in=tokens.expires_in)


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT, dependencies=[Depends(require_xhr)])
async def logout(
    request: Request,
    response: Response,
    service: AuthServiceDep,
    settings: SettingsDep,
    meta: MetaDep,
) -> None:
    token = request.cookies.get(settings.refresh_cookie_name)
    await service.logout(refresh_token=token, meta=meta)
    _clear_refresh_cookie(response, settings)


@router.get("/sessions", response_model=list[SessionOut])
async def list_sessions(current: CurrentDep, service: AuthServiceDep) -> list[SessionOut]:
    records = await service.list_sessions(current.user)
    return [
        SessionOut(
            id=r.family_id,
            created_at=r.created_at,
            last_used_at=r.last_used_at,
            expires_at=r.expires_at,
            user_agent=r.user_agent,
            ip=str(r.ip) if r.ip else None,
            current=r.family_id == current.claims.session_id,
        )
        for r in records
    ]


@router.delete("/sessions/{session_id}", status_code=status.HTTP_204_NO_CONTENT)
async def revoke_session(
    session_id: uuid.UUID, current: CurrentDep, service: AuthServiceDep, meta: MetaDep
) -> None:
    await service.revoke_session(current.user, session_id, meta)
