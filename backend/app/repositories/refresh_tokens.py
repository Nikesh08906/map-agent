"""Refresh-token sessions. Every query is scoped to the owning user where a user is known."""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import RefreshToken


class RefreshTokenRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def add(self, token: RefreshToken) -> RefreshToken:
        self.session.add(token)
        await self.session.flush()
        return token

    async def get_by_hash_for_update(self, token_hash: str) -> RefreshToken | None:
        stmt = select(RefreshToken).where(RefreshToken.token_hash == token_hash).with_for_update()
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def revoke_family(self, family_id: uuid.UUID, *, reason: str, now: datetime) -> int:
        stmt = (
            update(RefreshToken)
            .where(RefreshToken.family_id == family_id, RefreshToken.revoked_at.is_(None))
            .values(revoked_at=now, revoked_reason=reason)
        )
        result = await self.session.execute(stmt)
        return int(result.rowcount)  # type: ignore[attr-defined]

    async def revoke_all_for_user(
        self,
        user_id: uuid.UUID,
        *,
        reason: str,
        now: datetime,
        except_family: uuid.UUID | None = None,
    ) -> int:
        stmt = update(RefreshToken).where(
            RefreshToken.user_id == user_id, RefreshToken.revoked_at.is_(None)
        )
        if except_family is not None:
            stmt = stmt.where(RefreshToken.family_id != except_family)
        result = await self.session.execute(stmt.values(revoked_at=now, revoked_reason=reason))
        return int(result.rowcount)  # type: ignore[attr-defined]

    async def family_is_active(
        self, user_id: uuid.UUID, family_id: uuid.UUID, now: datetime
    ) -> bool:
        stmt = select(func.count()).where(
            RefreshToken.user_id == user_id,
            RefreshToken.family_id == family_id,
            RefreshToken.revoked_at.is_(None),
            RefreshToken.expires_at > now,
        )
        return bool((await self.session.execute(stmt)).scalar_one())

    async def active_sessions(self, user_id: uuid.UUID, now: datetime) -> list[RefreshToken]:
        """The live (unrevoked, unexpired) token of each of the user's session families."""
        stmt = (
            select(RefreshToken)
            .where(
                RefreshToken.user_id == user_id,
                RefreshToken.revoked_at.is_(None),
                RefreshToken.expires_at > now,
            )
            .order_by(RefreshToken.created_at.desc())
        )
        return list((await self.session.execute(stmt)).scalars())

    async def family_belongs_to(self, user_id: uuid.UUID, family_id: uuid.UUID) -> bool:
        stmt = select(func.count()).where(
            RefreshToken.user_id == user_id, RefreshToken.family_id == family_id
        )
        return bool((await self.session.execute(stmt)).scalar_one())

    async def first_issued_at(self, family_id: uuid.UUID) -> datetime | None:
        stmt = select(func.min(RefreshToken.created_at)).where(RefreshToken.family_id == family_id)
        return (await self.session.execute(stmt)).scalar_one_or_none()
