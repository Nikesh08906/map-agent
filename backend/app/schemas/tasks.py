from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.core.states import Domain, TaskStatus, WorkflowStatus
from app.schemas.files import FileOut

ExportFormat = Literal["pdf", "docx", "csv", "json"]


def _default_formats() -> list[ExportFormat]:
    return ["pdf"]


class TaskSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    require_plan_approval: bool = True
    export_formats: list[ExportFormat] = Field(
        default_factory=_default_formats, min_length=1, max_length=4
    )
    max_cost_usd: Decimal | None = Field(default=None, gt=0, le=100)

    @field_validator("export_formats")
    @classmethod
    def _unique(cls, value: list[ExportFormat]) -> list[ExportFormat]:
        return list(dict.fromkeys(value))


class TaskCreateIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    goal: str = Field(min_length=10, max_length=4000)
    title: str | None = Field(default=None, min_length=1, max_length=200)
    instructions: str | None = Field(default=None, max_length=8000)
    file_ids: list[uuid.UUID] = Field(default_factory=list, max_length=20)
    settings: TaskSettings = Field(default_factory=TaskSettings)

    @field_validator("goal")
    @classmethod
    def _strip_goal(cls, value: str) -> str:
        value = value.strip()
        if len(value) < 10:
            raise ValueError("Describe the goal in at least 10 characters")
        return value

    @field_validator("file_ids")
    @classmethod
    def _unique_files(cls, value: list[uuid.UUID]) -> list[uuid.UUID]:
        return list(dict.fromkeys(value))


class WorkflowSummary(BaseModel):
    id: uuid.UUID
    status: WorkflowStatus
    version_no: int


class TaskOut(BaseModel):
    id: uuid.UUID
    title: str
    goal: str
    instructions: str | None
    domain: Domain | None
    status: TaskStatus
    settings: TaskSettings
    files: list[FileOut]
    current_workflow: WorkflowSummary | None
    created_at: datetime
    updated_at: datetime
    completed_at: datetime | None


class TaskSummaryOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    title: str
    status: TaskStatus
    domain: Domain | None
    created_at: datetime
    updated_at: datetime
    completed_at: datetime | None
