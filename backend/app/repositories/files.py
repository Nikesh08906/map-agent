"""File persistence. Every user-facing query is scoped by ``owner_id``."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta

from sqlalchemy import and_, delete, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.states import TERMINAL_TASK_STATES, FileStatus, FileType
from app.models import File, KnowledgeChunk, Task, TaskFile
from app.repositories.pagination import decode_cursor


class FileRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def add(self, file: File) -> File:
        self.session.add(file)
        await self.session.flush()
        return file

    async def get_owned(self, owner_id: uuid.UUID, file_id: uuid.UUID) -> File | None:
        stmt = select(File).where(
            File.id == file_id, File.owner_id == owner_id, File.deleted_at.is_(None)
        )
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def get_many_owned(self, owner_id: uuid.UUID, file_ids: list[uuid.UUID]) -> list[File]:
        stmt = select(File).where(
            File.id.in_(file_ids), File.owner_id == owner_id, File.deleted_at.is_(None)
        )
        return list((await self.session.execute(stmt)).scalars())

    async def list_owned(
        self,
        owner_id: uuid.UUID,
        *,
        limit: int,
        cursor: str | None,
        status: FileStatus | None,
        file_type: FileType | None,
        query: str | None,
    ) -> list[File]:
        stmt = select(File).where(File.owner_id == owner_id, File.deleted_at.is_(None))
        if status:
            stmt = stmt.where(File.status == status)
        if file_type:
            stmt = stmt.where(File.detected_type == file_type)
        if query:
            ts = func.websearch_to_tsquery("english", query)
            stmt = stmt.where(
                or_(
                    File.search.op("@@")(ts),
                    File.original_name.ilike(f"%{_escape_like(query)}%", escape="\\"),
                )
            )
        if cursor:
            created, row_id = decode_cursor(cursor)
            stmt = stmt.where(
                or_(File.created_at < created, and_(File.created_at == created, File.id < row_id))
            )
        stmt = stmt.order_by(File.created_at.desc(), File.id.desc()).limit(limit + 1)
        return list((await self.session.execute(stmt)).scalars())

    async def used_bytes(self, owner_id: uuid.UUID) -> int:
        stmt = select(func.coalesce(func.sum(File.size_bytes), 0)).where(
            File.owner_id == owner_id, File.deleted_at.is_(None)
        )
        return int((await self.session.execute(stmt)).scalar_one())

    async def linked_to_active_task(self, owner_id: uuid.UUID, file_id: uuid.UUID) -> bool:
        stmt = (
            select(func.count())
            .select_from(TaskFile)
            .join(Task, Task.id == TaskFile.task_id)
            .where(
                TaskFile.file_id == file_id,
                Task.owner_id == owner_id,
                Task.deleted_at.is_(None),
                Task.status.not_in(TERMINAL_TASK_STATES),
            )
        )
        return bool((await self.session.execute(stmt)).scalar_one())

    # --- processing queue (system sessions only) ------------------------------------------

    async def claim_next_for_processing(
        self, worker_id: str, now: datetime, lease: timedelta, max_attempts: int
    ) -> File | None:
        stmt = (
            select(File)
            .where(
                File.deleted_at.is_(None),
                File.processing_attempts < max_attempts,
                or_(
                    File.status == FileStatus.UPLOADED,
                    and_(File.status == FileStatus.PROCESSING, File.lease_expires_at < now),
                ),
            )
            .order_by(File.created_at)
            .limit(1)
            .with_for_update(skip_locked=True)
        )
        file = (await self.session.execute(stmt)).scalar_one_or_none()
        if file is None:
            return None
        file.status = FileStatus.PROCESSING
        file.processing_attempts += 1
        file.lease_owner = worker_id
        file.lease_expires_at = now + lease
        await self.session.flush()
        return file

    async def fail_exhausted(self, max_attempts: int, now: datetime) -> int:
        """Files whose processing kept crashing the worker are failed, not retried forever."""
        stmt = (
            update(File)
            .where(
                File.status == FileStatus.PROCESSING,
                File.lease_expires_at < now,
                File.processing_attempts >= max_attempts,
            )
            .values(
                status=FileStatus.FAILED,
                error_code="processing_failed",
                error_message="The file could not be processed.",
                lease_owner=None,
                lease_expires_at=None,
            )
        )
        return int((await self.session.execute(stmt)).rowcount)  # type: ignore[attr-defined]

    async def replace_chunks(
        self, file: File, chunks: list[tuple[int, str, dict[str, object]]]
    ) -> None:
        await self.session.execute(delete(KnowledgeChunk).where(KnowledgeChunk.file_id == file.id))
        for ordinal, text_value, span in chunks:
            self.session.add(
                KnowledgeChunk(
                    file_id=file.id,
                    owner_id=file.owner_id,
                    ordinal=ordinal,
                    text=text_value,
                    source_span=span,
                    search=func.to_tsvector("english", text_value),
                )
            )
        await self.session.flush()


def _escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
