"""Results, their files, and exports for the signed-in user.

Undelivered results (verification did not pass) are visible on their task, marked as such,
so the person can see what went wrong; only delivered results can be exported, and the
history list shows delivered results unless asked otherwise.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import ConflictError, NotFoundError
from app.core.states import ExportStatus
from app.models import Artifact, Export, Result, VerificationReport, Workflow
from app.orchestration.exports import enqueue
from app.repositories.audit import AuditRepository, RequestMeta
from app.repositories.results import ResultRepository
from app.repositories.tasks import TaskRepository
from app.storage.base import ObjectNotFoundError, ObjectStore


@dataclass(frozen=True, slots=True)
class ResultView:
    result: Result
    verification: VerificationReport | None
    artifacts: list[Artifact]
    exports: list[Export]


@dataclass(frozen=True, slots=True)
class Download:
    artifact: Artifact
    chunks: AsyncIterator[bytes]


class ResultService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.repo = ResultRepository(session)

    async def _view(self, result: Result) -> ResultView:
        return ResultView(
            result,
            await self.repo.verification(result.verification_report_id),
            await self.repo.artifacts(result.id),
            await self.repo.exports(result.id),
        )

    async def get(self, owner_id: uuid.UUID, result_id: uuid.UUID) -> ResultView:
        result = await self.repo.get_owned(owner_id, result_id)
        if result is None:
            raise NotFoundError("Result not found.")
        return await self._view(result)

    async def for_task(self, owner_id: uuid.UUID, task_id: uuid.UUID) -> ResultView:
        task = await TaskRepository(self.session).get_owned(owner_id, task_id)
        if task is None:
            raise NotFoundError("Task not found.")
        result = (
            await self.repo.for_workflow(owner_id, task.current_workflow_id)
            if task.current_workflow_id
            else None
        )
        if result is None:
            raise NotFoundError("This task has no result yet.")
        return await self._view(result)

    async def list_results(
        self, owner_id: uuid.UUID, *, limit: int, cursor: str | None, delivered_only: bool
    ) -> list[tuple[Result, str]]:
        return await self.repo.list_owned(
            owner_id, limit=limit, cursor=cursor, delivered_only=delivered_only
        )

    async def artifact(self, owner_id: uuid.UUID, artifact_id: uuid.UUID) -> Artifact:
        artifact = await self.repo.artifact_owned(owner_id, artifact_id)
        if artifact is None:
            raise NotFoundError("File not found.")
        return artifact

    async def download(
        self, owner_id: uuid.UUID, artifact_id: uuid.UUID, store: ObjectStore, meta: RequestMeta
    ) -> Download:
        artifact = await self.artifact(owner_id, artifact_id)
        stream = store.stream(artifact.storage_key)
        try:
            first = await anext(stream)
        except StopAsyncIteration:
            first = b""
        except ObjectNotFoundError:
            raise NotFoundError("File not found.") from None

        async def chunks() -> AsyncIterator[bytes]:
            if first:
                yield first
            async for chunk in stream:
                yield chunk

        await AuditRepository(self.session).record(
            "artifact.downloaded",
            meta,
            user_id=owner_id,
            target_type="artifact",
            target_id=str(artifact.id),
        )
        return Download(artifact, chunks())

    async def request_export(
        self, owner_id: uuid.UUID, result_id: uuid.UUID, fmt: str, meta: RequestMeta
    ) -> Export:
        result = await self.repo.get_owned(owner_id, result_id)
        if result is None:
            raise NotFoundError("Result not found.")
        if not result.delivered:
            raise ConflictError("Only results that passed verification can be exported.")
        for existing in await self.repo.exports(result.id):
            if existing.format == fmt and existing.status in (
                ExportStatus.PENDING,
                ExportStatus.RUNNING,
            ):
                return existing  # already on its way
        (job,) = enqueue(self.session, result, [fmt], on_demand=True)
        await AuditRepository(self.session).record(
            "export.requested",
            meta,
            user_id=owner_id,
            target_type="result",
            target_id=str(result.id),
            details={"format": fmt},
        )
        await self.session.flush()
        await self.session.refresh(job)
        return job

    async def workflows(self, task_id: uuid.UUID) -> list[Workflow]:
        return await self.repo.workflows_for_task(task_id)

    async def export(self, owner_id: uuid.UUID, export_id: uuid.UUID) -> Export:
        job = await self.repo.export_owned(owner_id, export_id)
        if job is None:
            raise NotFoundError("Export not found.")
        return job
