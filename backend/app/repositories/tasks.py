"""Task persistence. Every query is scoped by ``owner_id``."""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.states import Domain, TaskStatus
from app.models import File, Task, TaskFile, Workflow, WorkflowEvent
from app.repositories.pagination import decode_cursor


class TaskRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def add(self, task: Task) -> Task:
        self.session.add(task)
        await self.session.flush()
        return task

    async def workflow_versions(self, task_id: uuid.UUID) -> list[int]:
        stmt = select(Workflow.version_no).where(Workflow.task_id == task_id)
        return list((await self.session.execute(stmt)).scalars())

    async def get_owned(
        self, owner_id: uuid.UUID, task_id: uuid.UUID, *, lock: bool = False
    ) -> Task | None:
        stmt = select(Task).where(
            Task.id == task_id, Task.owner_id == owner_id, Task.deleted_at.is_(None)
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
        status: TaskStatus | None,
        domain: Domain | None,
        query: str | None,
        created_from: datetime | None,
        created_to: datetime | None,
    ) -> list[Task]:
        stmt = select(Task).where(Task.owner_id == owner_id, Task.deleted_at.is_(None))
        if status:
            stmt = stmt.where(Task.status == status)
        if domain:
            stmt = stmt.where(Task.domain == domain)
        if query:
            stmt = stmt.where(Task.search.op("@@")(func.websearch_to_tsquery("english", query)))
        if created_from:
            stmt = stmt.where(Task.created_at >= created_from)
        if created_to:
            stmt = stmt.where(Task.created_at < created_to)
        if cursor:
            created, row_id = decode_cursor(cursor)
            stmt = stmt.where(
                or_(Task.created_at < created, and_(Task.created_at == created, Task.id < row_id))
            )
        stmt = stmt.order_by(Task.created_at.desc(), Task.id.desc()).limit(limit + 1)
        return list((await self.session.execute(stmt)).scalars())

    async def files_for(self, task_id: uuid.UUID) -> list[File]:
        stmt = (
            select(File)
            .join(TaskFile, TaskFile.file_id == File.id)
            .where(TaskFile.task_id == task_id)
            .order_by(File.created_at)
        )
        return list((await self.session.execute(stmt)).scalars())

    async def link_files(self, task_id: uuid.UUID, file_ids: list[uuid.UUID]) -> None:
        for file_id in file_ids:
            self.session.add(TaskFile(task_id=task_id, file_id=file_id))
        await self.session.flush()

    async def add_workflow(self, workflow: Workflow) -> Workflow:
        self.session.add(workflow)
        await self.session.flush()
        return workflow

    async def get_workflow(self, workflow_id: uuid.UUID) -> Workflow | None:
        return await self.session.get(Workflow, workflow_id)

    async def add_event(self, event: WorkflowEvent) -> None:
        self.session.add(event)
        await self.session.flush()
