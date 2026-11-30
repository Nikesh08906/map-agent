from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict

from app.core.states import FileStatus, FileType, ScanStatus


class FileError(BaseModel):
    code: str
    message: str


class FileOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    original_name: str
    content_type: str
    detected_type: FileType | None
    size_bytes: int
    sha256: str
    status: FileStatus
    scan_status: ScanStatus
    error: FileError | None
    metadata: dict[str, Any]
    parent_file_id: uuid.UUID | None
    created_at: datetime
    processed_at: datetime | None


class SupportedType(BaseModel):
    type: FileType
    extensions: list[str]


class SupportedTypesOut(BaseModel):
    max_file_bytes: int
    types: list[SupportedType]
    archive_limits: dict[str, int]
