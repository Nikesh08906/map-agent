"""Tasks, files and the task-file link."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Computed,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, TSVECTOR
from sqlalchemy.orm import Mapped, mapped_column

from app.core.states import Domain, FileStatus, FileType, ScanStatus, TaskFileRole, TaskStatus
from app.db.base import Base, IdMixin, TimestampMixin, pg_enum, tstz


class Task(IdMixin, TimestampMixin, Base):
    __tablename__ = "tasks"
    __table_args__ = (
        Index("ix_tasks_owner_id_created_at", "owner_id", "created_at"),
        Index("ix_tasks_owner_id_status", "owner_id", "status"),
        Index("ix_tasks_search", "search", postgresql_using="gin"),
    )

    owner_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"), nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    goal: Mapped[str] = mapped_column(Text, nullable=False)
    instructions: Mapped[str | None] = mapped_column(Text)
    domain: Mapped[Domain | None] = mapped_column(pg_enum(Domain, "domain"))
    settings: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    status: Mapped[TaskStatus] = mapped_column(
        pg_enum(TaskStatus, "task_status"), nullable=False, default=TaskStatus.CREATED
    )
    # Plain FK (no constraint) avoids a tasks<->workflows cycle; integrity kept by the service.
    current_workflow_id: Mapped[uuid.UUID | None] = mapped_column()
    search: Mapped[str] = mapped_column(
        TSVECTOR,
        Computed(
            "to_tsvector('english', coalesce(title, '') || ' ' || coalesce(goal, ''))",
            persisted=True,
        ),
    )
    completed_at: Mapped[datetime | None] = mapped_column(tstz())
    deleted_at: Mapped[datetime | None] = mapped_column(tstz())
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)


class File(IdMixin, TimestampMixin, Base):
    __tablename__ = "files"
    __table_args__ = (
        Index("ix_files_owner_id_created_at", "owner_id", "created_at"),
        Index("ix_files_owner_id_sha256", "owner_id", "sha256"),
        Index("ix_files_search", "search", postgresql_using="gin"),
        CheckConstraint("size_bytes >= 0", name="size_non_negative"),
        Index(
            "ix_files_processing_queue",
            "created_at",
            postgresql_where=text("status IN ('UPLOADED', 'PROCESSING') AND deleted_at IS NULL"),
        ),
    )

    owner_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"), nullable=False)
    storage_key: Mapped[str] = mapped_column(String(255), unique=True, nullable=False)
    original_name: Mapped[str] = mapped_column(String(255), nullable=False)
    content_type: Mapped[str] = mapped_column(String(127), nullable=False)
    detected_type: Mapped[FileType | None] = mapped_column(pg_enum(FileType, "file_type"))
    size_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[FileStatus] = mapped_column(
        pg_enum(FileStatus, "file_status"), nullable=False, default=FileStatus.UPLOADED
    )
    scan_status: Mapped[ScanStatus] = mapped_column(
        pg_enum(ScanStatus, "scan_status"), nullable=False, default=ScanStatus.NOT_SCANNED
    )
    error_code: Mapped[str | None] = mapped_column(String(64))
    error_message: Mapped[str | None] = mapped_column(Text)
    file_metadata: Mapped[dict[str, Any]] = mapped_column(
        "metadata", JSONB, nullable=False, default=dict
    )
    extracted_text_key: Mapped[str | None] = mapped_column(String(255))
    search: Mapped[str | None] = mapped_column(TSVECTOR)
    scan_detail: Mapped[str | None] = mapped_column(String(255))
    parent_file_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("files.id"))
    processing_attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    lease_owner: Mapped[str | None] = mapped_column(String(128))
    lease_expires_at: Mapped[datetime | None] = mapped_column(tstz())
    processed_at: Mapped[datetime | None] = mapped_column(tstz())
    expires_at: Mapped[datetime | None] = mapped_column(tstz())
    deleted_at: Mapped[datetime | None] = mapped_column(tstz())


class TaskFile(Base):
    __tablename__ = "task_files"

    task_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tasks.id"), primary_key=True)
    file_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("files.id"), primary_key=True, index=True)
    role: Mapped[TaskFileRole] = mapped_column(
        pg_enum(TaskFileRole, "task_file_role"), nullable=False, default=TaskFileRole.INPUT
    )


class ArchiveEntry(IdMixin, Base):
    __tablename__ = "archive_entries"
    __table_args__ = (Index("uq_archive_entries_file_path", "file_id", "entry_path", unique=True),)

    file_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("files.id"), nullable=False)
    entry_path: Mapped[str] = mapped_column(String(1024), nullable=False)
    child_file_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("files.id"))
