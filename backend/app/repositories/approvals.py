from __future__ import annotations

import uuid

from sqlalchemy import and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.states import ApprovalStatus
from app.models import ApprovalDecision, ApprovalRequest
from app.repositories.pagination import decode_cursor


class ApprovalRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get_owned(
        self, owner_id: uuid.UUID, approval_id: uuid.UUID, *, lock: bool = False
    ) -> ApprovalRequest | None:
        stmt = select(ApprovalRequest).where(
            ApprovalRequest.id == approval_id, ApprovalRequest.owner_id == owner_id
        )
        if lock:
            stmt = stmt.with_for_update()
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def list_owned(
        self,
        owner_id: uuid.UUID,
        *,
        limit: int,
        cursor: str | None,
        status: ApprovalStatus | None,
        task_id: uuid.UUID | None,
    ) -> list[ApprovalRequest]:
        stmt = select(ApprovalRequest).where(ApprovalRequest.owner_id == owner_id)
        if status:
            stmt = stmt.where(ApprovalRequest.status == status)
        if task_id:
            stmt = stmt.where(ApprovalRequest.task_id == task_id)
        if cursor:
            created, row_id = decode_cursor(cursor)
            stmt = stmt.where(
                or_(
                    ApprovalRequest.created_at < created,
                    and_(ApprovalRequest.created_at == created, ApprovalRequest.id < row_id),
                )
            )
        stmt = stmt.order_by(ApprovalRequest.created_at.desc(), ApprovalRequest.id.desc())
        return list((await self.session.execute(stmt.limit(limit + 1))).scalars())

    async def decisions(self, approval_id: uuid.UUID) -> list[ApprovalDecision]:
        stmt = (
            select(ApprovalDecision)
            .where(ApprovalDecision.request_id == approval_id)
            .order_by(ApprovalDecision.created_at)
        )
        return list((await self.session.execute(stmt)).scalars())
