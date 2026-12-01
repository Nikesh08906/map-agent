from __future__ import annotations

import uuid

from sqlalchemy import and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Artifact, Export, Result, Task, VerificationReport, Workflow
from app.repositories.pagination import decode_cursor


class ResultRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get_owned(self, owner_id: uuid.UUID, result_id: uuid.UUID) -> Result | None:
        stmt = select(Result).where(Result.id == result_id, Result.owner_id == owner_id)
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def for_workflow(self, owner_id: uuid.UUID, workflow_id: uuid.UUID) -> Result | None:
        stmt = select(Result).where(Result.workflow_id == workflow_id, Result.owner_id == owner_id)
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def list_owned(
        self, owner_id: uuid.UUID, *, limit: int, cursor: str | None, delivered_only: bool
    ) -> list[tuple[Result, str]]:
        stmt = (
            select(Result, Task.title)
            .join(Task, Task.id == Result.task_id)
            .where(Result.owner_id == owner_id, Task.deleted_at.is_(None))
        )
        if delivered_only:
            stmt = stmt.where(Result.delivered.is_(True))
        if cursor:
            created, row_id = decode_cursor(cursor)
            stmt = stmt.where(
                or_(
                    Result.created_at < created,
                    and_(Result.created_at == created, Result.id < row_id),
                )
            )
        stmt = stmt.order_by(Result.created_at.desc(), Result.id.desc()).limit(limit + 1)
        return [(r, t) for r, t in (await self.session.execute(stmt)).all()]

    async def artifacts(self, result_id: uuid.UUID) -> list[Artifact]:
        stmt = (
            select(Artifact)
            .where(Artifact.result_id == result_id)
            .order_by(Artifact.created_at, Artifact.filename)
        )
        return list((await self.session.execute(stmt)).scalars())

    async def exports(self, result_id: uuid.UUID) -> list[Export]:
        stmt = select(Export).where(Export.result_id == result_id).order_by(Export.created_at)
        return list((await self.session.execute(stmt)).scalars())

    async def verification(self, report_id: uuid.UUID | None) -> VerificationReport | None:
        if report_id is None:
            return None
        return await self.session.get(VerificationReport, report_id)

    async def artifact_owned(self, owner_id: uuid.UUID, artifact_id: uuid.UUID) -> Artifact | None:
        stmt = select(Artifact).where(Artifact.id == artifact_id, Artifact.owner_id == owner_id)
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def export_owned(self, owner_id: uuid.UUID, export_id: uuid.UUID) -> Export | None:
        stmt = select(Export).where(Export.id == export_id, Export.owner_id == owner_id)
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def workflows_for_task(self, task_id: uuid.UUID) -> list[Workflow]:
        stmt = (
            select(Workflow).where(Workflow.task_id == task_id).order_by(Workflow.version_no.desc())
        )
        return list((await self.session.execute(stmt)).scalars())
