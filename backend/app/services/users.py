"""Profile use cases for the signed-in user."""

from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession

from app.models import User
from app.repositories.audit import AuditRepository, RequestMeta


class UserService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.audit = AuditRepository(session)

    async def update_profile(self, user: User, *, display_name: str, meta: RequestMeta) -> User:
        user.display_name = display_name
        await self.session.flush()
        await self.audit.record("user.profile_updated", meta, user_id=user.id)
        return user
