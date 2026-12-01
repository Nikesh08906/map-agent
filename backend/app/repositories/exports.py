from __future__ import annotations

import uuid
from datetime import datetime, timedelta

from sqlalchemy import and_, or_, select
from sqlalchemy.dialects.postgresql import array
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.states import ExportStatus
from app.models import Artifact, Export


class ExportRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def claim_next(
        self, worker_id: str, now: datetime, lease: timedelta, max_attempts: int
    ) -> Export | None:
        stmt = (
            select(Export)
            .where(
                Export.attempts < max_attempts,
                or_(
                    Export.status == ExportStatus.PENDING,
                    and_(Export.status == ExportStatus.RUNNING, Export.lease_expires_at < now),
                ),
            )
            .order_by(Export.created_at)
            .limit(1)
            .with_for_update(skip_locked=True)
        )
        export = (await self.session.execute(stmt)).scalar_one_or_none()
        if export is not None:
            export.status = ExportStatus.RUNNING
            export.attempts += 1
            export.lease_owner = worker_id
            export.lease_expires_at = now + lease
        return export

    async def exhausted(self, now: datetime, max_attempts: int) -> list[Export]:
        """Jobs whose worker kept dying: no attempts left and the last lease ran out."""
        stmt = (
            select(Export)
            .where(
                Export.status == ExportStatus.RUNNING,
                Export.attempts >= max_attempts,
                Export.lease_expires_at < now,
            )
            .limit(20)
            .with_for_update(skip_locked=True)
        )
        return list((await self.session.execute(stmt)).scalars())

    async def expired_artifacts(self, now: datetime, limit: int = 50) -> list[Artifact]:
        stmt = (
            select(Artifact)
            .where(Artifact.expires_at.is_not(None), Artifact.expires_at < now)
            .limit(limit)
            .with_for_update(skip_locked=True)
        )
        return list((await self.session.execute(stmt)).scalars())

    async def for_artifacts(self, artifact_ids: list[uuid.UUID]) -> list[Export]:
        if not artifact_ids:
            return []
        ids = array([str(i) for i in artifact_ids])
        stmt = select(Export).where(Export.artifact_ids.has_any(ids)).with_for_update()
        return list((await self.session.execute(stmt)).scalars())
