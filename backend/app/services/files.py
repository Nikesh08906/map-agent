"""File upload, listing, download and deletion for the signed-in user."""

from __future__ import annotations

import hashlib
import tempfile
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from typing import BinaryIO

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import utcnow
from app.core.config import Settings
from app.core.errors import AppError, ConflictError, NotFoundError
from app.core.ids import uuid7
from app.core.states import FileStatus, FileType, ScanStatus
from app.models import File
from app.repositories.audit import AuditRepository, RequestMeta
from app.repositories.files import FileRepository
from app.security.archives import ArchiveLimits, inspect_zip
from app.security.uploads import FileTooLargeError, detect_file_type, sanitize_filename
from app.storage.base import ObjectStore, StorageError, file_key

READ_CHUNK = 1024 * 1024


class QuotaExceededError(AppError):
    status_code = 409
    code = "quota_exceeded"
    title = "Storage quota exceeded"


class FileNotDownloadableError(AppError):
    status_code = 409
    code = "file_rejected"
    title = "File is not available"


class StorageUnavailableError(AppError):
    status_code = 503
    code = "storage_unavailable"
    title = "File storage is unavailable"


def archive_limits(settings: Settings) -> ArchiveLimits:
    return ArchiveLimits(
        max_entries=settings.zip_max_entries,
        max_total_uncompressed=settings.zip_max_total_uncompressed_bytes,
        max_entry_size=settings.zip_max_entry_bytes,
        max_ratio=settings.zip_max_compression_ratio,
    )


@dataclass(frozen=True, slots=True)
class Download:
    file: File
    chunks: AsyncIterator[bytes]


class FileService:
    def __init__(self, session: AsyncSession, settings: Settings, store: ObjectStore) -> None:
        self.session = session
        self.settings = settings
        self.store = store
        self.files = FileRepository(session)
        self.audit = AuditRepository(session)

    async def upload(
        self, owner_id: uuid.UUID, stream: BinaryIO, filename: str, meta: RequestMeta
    ) -> File:
        name = sanitize_filename(filename)
        with tempfile.TemporaryDirectory(prefix="map-upload-") as tmp:
            path = Path(tmp) / "upload"
            size, digest = self._spool(stream, path)
            if size == 0:
                raise AppError("The file is empty.")
            detected = detect_file_type(path, name)
            if detected.file_type is FileType.ZIP:
                inspect_zip(path, archive_limits(self.settings))  # reject unsafe archives now
            used = await self.files.used_bytes(owner_id)
            if used + size > self.settings.user_storage_quota_bytes:
                raise QuotaExceededError(
                    "Uploading this file would exceed your storage quota. Delete files you no "
                    "longer need and try again."
                )
            file_id = uuid7()
            key = file_key(owner_id, file_id)
            try:
                await self.store.put_file(key, path, detected.content_type)
            except StorageError as exc:
                raise StorageUnavailableError("The file could not be stored. Try again.") from exc

        record = File(
            id=file_id,
            owner_id=owner_id,
            storage_key=key,
            original_name=name,
            content_type=detected.content_type,
            detected_type=detected.file_type,
            size_bytes=size,
            sha256=digest,
            status=FileStatus.UPLOADED,
            scan_status=ScanStatus.NOT_SCANNED,
            file_metadata={},
            expires_at=utcnow() + timedelta(days=self.settings.unlinked_upload_retention_days),
        )
        try:
            await self.files.add(record)
            await self.audit.record(
                "file.uploaded",
                meta,
                user_id=owner_id,
                target_type="file",
                target_id=str(file_id),
                details={"type": detected.file_type.value, "size": size},
            )
        except Exception:
            await self.store.delete(key)  # compensate: no orphaned object without a row
            raise
        return record

    def _spool(self, stream: BinaryIO, path: Path) -> tuple[int, str]:
        limit = self.settings.max_upload_bytes
        digest = hashlib.sha256()
        size = 0
        with path.open("wb") as out:
            while chunk := stream.read(READ_CHUNK):
                size += len(chunk)
                if size > limit:
                    raise FileTooLargeError(f"Files can be at most {limit // (1024 * 1024)} MB.")
                digest.update(chunk)
                out.write(chunk)
        return size, digest.hexdigest()

    async def get(self, owner_id: uuid.UUID, file_id: uuid.UUID) -> File:
        file = await self.files.get_owned(owner_id, file_id)
        if file is None:
            raise NotFoundError("File not found.")
        return file

    async def download(
        self, owner_id: uuid.UUID, file_id: uuid.UUID, meta: RequestMeta
    ) -> Download:
        file = await self.get(owner_id, file_id)
        if file.status is FileStatus.REJECTED or file.scan_status is ScanStatus.INFECTED:
            raise FileNotDownloadableError("This file was rejected and can't be downloaded.")
        await self.audit.record(
            "file.downloaded", meta, user_id=owner_id, target_type="file", target_id=str(file.id)
        )
        return Download(file=file, chunks=self.store.stream(file.storage_key))

    async def delete(self, owner_id: uuid.UUID, file_id: uuid.UUID, meta: RequestMeta) -> str:
        """Soft-delete the row; returns the storage key to remove after commit."""
        file = await self.get(owner_id, file_id)
        if await self.files.linked_to_active_task(owner_id, file_id):
            raise ConflictError("This file is used by a task that is still running.")
        file.deleted_at = utcnow()
        await self.session.flush()
        await self.audit.record(
            "file.deleted", meta, user_id=owner_id, target_type="file", target_id=str(file_id)
        )
        return file.storage_key
