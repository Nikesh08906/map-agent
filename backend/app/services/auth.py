"""Authentication use cases: registration, login, refresh rotation, logout, sessions and
password change. Each public method is one transaction (committed by the caller's unit of
work in the API layer)."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import utcnow
from app.core.config import Settings
from app.core.errors import (
    AppError,
    ConflictError,
    NotFoundError,
    RateLimitedError,
    UnauthenticatedError,
)
from app.core.security import (
    AccessTokenClaims,
    burn_password_check,
    create_access_token,
    hash_password,
    hash_refresh_token,
    new_refresh_token,
    password_needs_rehash,
    verify_password,
)
from app.models import RefreshToken, User
from app.repositories.audit import AuditRepository, RequestMeta
from app.repositories.refresh_tokens import RefreshTokenRepository
from app.repositories.users import UserRepository
from app.security.rate_limit import RateLimiter


class WeakPasswordError(AppError):
    status_code = 422
    code = "weak_password"
    title = "Password does not meet requirements"


@dataclass(frozen=True, slots=True)
class IssuedTokens:
    access_token: str
    expires_in: int
    refresh_token: str
    refresh_expires_in: int
    user: User


INVALID_CREDENTIALS = "Email or password is incorrect."


class AuthService:
    def __init__(self, session: AsyncSession, settings: Settings, limiter: RateLimiter) -> None:
        self.session = session
        self.settings = settings
        self.limiter = limiter
        self.users = UserRepository(session)
        self.tokens = RefreshTokenRepository(session)
        self.audit = AuditRepository(session)

    # --- policy --------------------------------------------------------------------------

    def validate_password(self, password: str, *, email: str) -> None:
        problems: list[str] = []
        if len(password) < self.settings.password_min_length:
            problems.append(f"at least {self.settings.password_min_length} characters")
        if password.strip() != password:
            problems.append("no leading or trailing spaces")
        local_part = email.split("@", 1)[0].lower()
        if len(local_part) >= 3 and local_part in password.lower():
            problems.append("must not contain your email address")
        if len(set(password)) < 4:
            problems.append("too repetitive")
        if problems:
            raise WeakPasswordError("Password requirements: " + "; ".join(problems) + ".")

    def _check_rate(self, key: str, limit: int, window: int) -> None:
        retry_after = self.limiter.retry_after(key, limit, window)
        if retry_after is not None:
            raise RateLimitedError(retry_after)

    def check_ip_rate(self, meta: RequestMeta) -> None:
        key = f"auth-ip:{meta.ip}"
        self._check_rate(key, self.settings.auth_requests_per_minute_per_ip, 60)
        self.limiter.hit(key, 60)

    # --- use cases -----------------------------------------------------------------------

    async def register(
        self, *, email: str, password: str, display_name: str, meta: RequestMeta
    ) -> User:
        self.check_ip_rate(meta)
        email = email.strip().lower()
        self.validate_password(password, email=email)
        if await self.users.get_by_email(email) is not None:
            raise ConflictError("An account with this email already exists.")
        user = User(
            email=email,
            password_hash=hash_password(password),
            display_name=display_name,
            is_active=True,
            is_admin=False,
        )
        try:
            await self.users.add(user)
        except IntegrityError as exc:  # concurrent registration with the same email
            raise ConflictError("An account with this email already exists.") from exc
        await self.audit.record("auth.register", meta, user_id=user.id)
        return user

    async def login(self, *, email: str, password: str, meta: RequestMeta) -> IssuedTokens:
        self.check_ip_rate(meta)
        email = email.strip().lower()
        failure_key = f"login-fail:{meta.ip}:{email}"
        window = self.settings.login_failure_window_seconds
        self._check_rate(failure_key, self.settings.login_max_failures, window)

        user = await self.users.get_by_email(email)
        if user is None:
            burn_password_check(password)
            ok = False
        else:
            ok = verify_password(user.password_hash, password) and user.is_active
        if not ok or user is None:
            self.limiter.hit(failure_key, window)
            await self.audit.record(
                "auth.login_failed",
                meta,
                user_id=user.id if user else None,
                details={"email_known": user is not None},
            )
            await self.session.commit()  # the failure record must survive the error response
            raise UnauthenticatedError(INVALID_CREDENTIALS)

        self.limiter.reset(failure_key)
        if password_needs_rehash(user.password_hash):
            user.password_hash = hash_password(password)
        user.last_login_at = utcnow()
        tokens, _ = await self._issue(user, family_id=uuid.uuid4(), meta=meta)
        await self.audit.record("auth.login", meta, user_id=user.id)
        return tokens

    async def refresh(self, *, refresh_token: str | None, meta: RequestMeta) -> IssuedTokens:
        if not refresh_token:
            raise UnauthenticatedError("No session. Sign in again.")
        now = utcnow()
        record = await self.tokens.get_by_hash_for_update(hash_refresh_token(refresh_token))
        if record is None:
            raise UnauthenticatedError("Session is not valid. Sign in again.")
        if record.revoked_at is not None:
            if record.revoked_reason == "rotated":
                # A rotated token was presented again: assume theft, kill the whole family.
                await self.tokens.revoke_family(record.family_id, reason="reuse_detected", now=now)
                await self.audit.record(
                    "auth.refresh_reuse_detected",
                    meta,
                    user_id=record.user_id,
                    target_type="session",
                    target_id=str(record.family_id),
                )
                await self.session.commit()  # revocation must survive the error response
            raise UnauthenticatedError("Session is not valid. Sign in again.")
        if record.expires_at <= now:
            raise UnauthenticatedError("Session expired. Sign in again.")
        user = await self.users.get_active(record.user_id)
        if user is None or not user.is_active:
            await self.tokens.revoke_family(record.family_id, reason="user_inactive", now=now)
            await self.session.commit()
            raise UnauthenticatedError("Session is not valid. Sign in again.")

        tokens, new_record = await self._issue(
            user, family_id=record.family_id, meta=meta, expires_at=record.expires_at
        )
        record.revoked_at = now
        record.revoked_reason = "rotated"
        record.last_used_at = now
        record.replaced_by_id = new_record.id
        await self.session.flush()
        return tokens

    async def logout(self, *, refresh_token: str | None, meta: RequestMeta) -> None:
        if not refresh_token:
            return
        record = await self.tokens.get_by_hash_for_update(hash_refresh_token(refresh_token))
        if record is None:
            return
        await self.tokens.revoke_family(record.family_id, reason="logout", now=utcnow())
        await self.audit.record(
            "auth.logout",
            meta,
            user_id=record.user_id,
            target_type="session",
            target_id=str(record.family_id),
        )

    async def authenticate(self, claims: AccessTokenClaims) -> User:
        """Resolve a verified access token to an active user with a live session."""
        user = await self.users.get_active(claims.user_id)
        if user is None or not user.is_active:
            raise UnauthenticatedError("Authentication required.")
        if not await self.tokens.family_is_active(user.id, claims.session_id, utcnow()):
            raise UnauthenticatedError("Session has ended. Sign in again.")
        return user

    async def list_sessions(self, user: User) -> list[RefreshToken]:
        return await self.tokens.active_sessions(user.id, utcnow())

    async def revoke_session(self, user: User, family_id: uuid.UUID, meta: RequestMeta) -> None:
        if not await self.tokens.family_belongs_to(user.id, family_id):
            raise NotFoundError("Session not found.")
        await self.tokens.revoke_family(family_id, reason="user_revoked", now=utcnow())
        await self.audit.record(
            "auth.session_revoked",
            meta,
            user_id=user.id,
            target_type="session",
            target_id=str(family_id),
        )

    async def change_password(
        self,
        user: User,
        *,
        current_password: str,
        new_password: str,
        current_session: uuid.UUID,
        meta: RequestMeta,
    ) -> None:
        if not verify_password(user.password_hash, current_password):
            await self.audit.record("auth.password_change_failed", meta, user_id=user.id)
            await self.session.commit()
            raise UnauthenticatedError("Current password is incorrect.")
        self.validate_password(new_password, email=user.email)
        now = utcnow()
        user.password_hash = hash_password(new_password)
        user.password_changed_at = now
        revoked = await self.tokens.revoke_all_for_user(
            user.id, reason="password_changed", now=now, except_family=current_session
        )
        await self.audit.record(
            "auth.password_changed",
            meta,
            user_id=user.id,
            details={"other_sessions_revoked": revoked},
        )

    # --- internals -----------------------------------------------------------------------

    async def _issue(
        self,
        user: User,
        *,
        family_id: uuid.UUID,
        meta: RequestMeta,
        expires_at: datetime | None = None,
    ) -> tuple[IssuedTokens, RefreshToken]:
        now = utcnow()
        # A session's absolute lifetime is fixed at login; rotation never extends it.
        absolute_expiry = (
            expires_at
            if expires_at is not None
            else now + timedelta(days=self.settings.refresh_token_ttl_days)
        )
        token, token_hash = new_refresh_token()
        record = await self.tokens.add(
            RefreshToken(
                user_id=user.id,
                family_id=family_id,
                token_hash=token_hash,
                expires_at=absolute_expiry,
                last_used_at=now,
                user_agent=(meta.user_agent or "")[:512] or None,
                ip=meta.ip,
            )
        )
        access = create_access_token(self.settings, user.id, family_id)
        refresh_expires_in = int((absolute_expiry - now).total_seconds())
        issued = IssuedTokens(
            access_token=access,
            expires_in=self.settings.access_token_ttl_seconds,
            refresh_token=token,
            refresh_expires_in=refresh_expires_in,
            user=user,
        )
        return issued, record
