from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

from app.core.states import ArtifactKind, ExportStatus, VerificationStatus

ExportFormatName = Literal["pdf", "docx", "csv", "json"]


class ArtifactOut(BaseModel):
    id: uuid.UUID
    result_id: uuid.UUID | None
    kind: ArtifactKind
    filename: str
    content_type: str
    size_bytes: int
    sha256: str
    expires_at: datetime | None
    created_at: datetime


class ExportOut(BaseModel):
    id: uuid.UUID
    result_id: uuid.UUID
    format: ExportFormatName
    status: ExportStatus
    on_demand: bool
    artifact_ids: list[uuid.UUID]
    error: str | None
    created_at: datetime
    finished_at: datetime | None


class ExportIn(BaseModel):
    result_id: uuid.UUID
    format: ExportFormatName


class VerificationOut(BaseModel):
    status: VerificationStatus | None
    round: int | None
    checks: list[dict[str, Any]]
    criteria: list[dict[str, Any]]
    limitations: list[str]


class ResultOut(BaseModel):
    id: uuid.UUID
    task_id: uuid.UUID
    workflow_id: uuid.UUID
    summary: str
    delivered: bool
    verification: VerificationOut
    report: dict[str, Any]  # ReportDocument
    artifacts: list[ArtifactOut]
    exports: list[ExportOut]
    created_at: datetime


class ResultSummaryOut(BaseModel):
    id: uuid.UUID
    task_id: uuid.UUID
    task_title: str
    title: str
    summary: str
    delivered: bool
    verification_status: VerificationStatus | None
    created_at: datetime


class RerunIn(BaseModel):
    # Replaces the task's instructions for the new run (e.g. after a rejected plan).
    instructions: str | None = Field(default=None, max_length=4000)
