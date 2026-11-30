"""File processing worker: scans, validates archives, extracts metadata and text, and indexes
text for search. Durable: work is claimed from Postgres with a lease, so a crashed worker's
file is picked up again; files that crash processing repeatedly are failed, not retried
forever.

Run: ``python -m app.workers.file_processor``
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import os
import signal
import socket
import tempfile
from datetime import timedelta
from pathlib import Path
from typing import Any

from sqlalchemy import func

from app.core.clock import utcnow
from app.core.config import Settings, get_settings
from app.core.errors import AppError
from app.core.ids import uuid7
from app.core.states import FileStatus, FileType, ScanStatus
from app.db.session import Database
from app.models import ArchiveEntry, File
from app.observability.logging import configure_logging, get_logger
from app.repositories.files import FileRepository
from app.security.archives import extract_member, inspect_zip
from app.security.scanner import ClamdScanner, NoopScanner, Scanner
from app.security.uploads import detect_file_type, sanitize_filename
from app.services.files import archive_limits
from app.storage.base import ObjectStore, extracted_text_key, file_key
from app.storage.factory import build_object_store
from app.tools.parsing.sandbox import run_parser

log = get_logger("worker.files")
LEASE = timedelta(minutes=5)


def build_scanner(settings: Settings) -> Scanner:
    if settings.clamav_host:
        return ClamdScanner(settings.clamav_host, settings.clamav_port)
    return NoopScanner()


class FileProcessor:
    def __init__(
        self,
        db: Database,
        store: ObjectStore,
        scanner: Scanner,
        settings: Settings,
        worker_id: str | None = None,
    ) -> None:
        self.db, self.store, self.scanner, self.settings = db, store, scanner, settings
        self.worker_id = worker_id or f"{socket.gethostname()}:{os.getpid()}"

    async def process_next(self) -> bool:
        """Claim and fully process one file. Returns False when the queue is empty."""
        async with self.db.system_session() as session:
            repo = FileRepository(session)
            await repo.fail_exhausted(self.settings.file_processing_max_attempts, utcnow())
            file = await repo.claim_next_for_processing(
                self.worker_id, utcnow(), LEASE, self.settings.file_processing_max_attempts
            )
            await session.commit()
        if file is None:
            return False
        log.info("file.processing", file_id=str(file.id), type=str(file.detected_type))
        try:
            await self._process(file)
        except Exception as exc:  # never leave a file stuck; record a generic failure
            log.exception("file.processing_error", file_id=str(file.id))
            await self._finish(
                file.id,
                status=FileStatus.FAILED,
                error_code="processing_failed",
                error_message="The file could not be processed.",
                detail=type(exc).__name__,
            )
        return True

    async def _process(self, file: File) -> None:
        with tempfile.TemporaryDirectory(prefix="map-proc-") as tmp:
            path = Path(tmp) / "source"
            await self.store.download_to(file.storage_key, path)

            scan_status, scan_detail = await self.scanner.scan(path)
            if scan_status is ScanStatus.INFECTED:
                await self.store.delete(file.storage_key)
                await self._finish(
                    file.id,
                    status=FileStatus.REJECTED,
                    scan_status=scan_status,
                    scan_detail=scan_detail,
                    error_code="malware_detected",
                    error_message="Malware was detected; the file was deleted.",
                )
                return

            if file.detected_type is FileType.ZIP:
                await self._process_zip(file, path, Path(tmp), scan_status, scan_detail)
                return

            outcome = await run_parser(
                path,
                file.detected_type or FileType.TXT,
                file.original_name,
                max_chars=self.settings.extracted_text_max_chars,
                timeout_s=self.settings.parser_timeout_seconds,
                memory_mb=self.settings.parser_memory_limit_mb,
            )
            if not outcome.ok or outcome.result is None:
                await self._finish(
                    file.id,
                    status=FileStatus.FAILED,
                    scan_status=scan_status,
                    scan_detail=scan_detail,
                    error_code=outcome.code,
                    error_message=outcome.message,
                )
                return
            result: dict[str, Any] = outcome.result
            chunks = [(i, c["text"], c["span"]) for i, c in enumerate(result["chunks"])]
            text_key = None
            if chunks:
                text_key = extracted_text_key(file.owner_id, file.id)
                full_text = "\n\n".join(c[1] for c in chunks)
                await self.store.put_bytes(text_key, full_text.encode(), "text/plain")
            metadata = {
                **result["metadata"],
                "warnings": result["warnings"],
                "truncated": result["truncated"],
                "chunks": len(chunks),
            }
            await self._finish(
                file.id,
                status=FileStatus.READY,
                scan_status=scan_status,
                scan_detail=scan_detail,
                metadata=metadata,
                text_key=text_key,
                chunks=chunks,
            )

    async def _process_zip(
        self, file: File, path: Path, tmp: Path, scan_status: ScanStatus, scan_detail: str | None
    ) -> None:
        limits = archive_limits(self.settings)
        try:
            members = inspect_zip(path, limits)
        except AppError as exc:
            await self._finish(
                file.id,
                status=FileStatus.REJECTED,
                scan_status=scan_status,
                error_code="unsafe_archive",
                error_message=exc.detail,
            )
            return
        entries: list[dict[str, Any]] = []
        children: list[tuple[str, File]] = []
        for index, member in enumerate(members):
            name = sanitize_filename(member.path)
            dest = tmp / f"m{index}"
            try:
                size = extract_member(path, member.path, dest, limits.max_entry_size)
                detected = detect_file_type(dest, name)
                if detected.file_type is FileType.ZIP:
                    raise AppError("Nested archives are not supported.")
            except AppError as exc:
                entries.append({"path": member.path, "status": "skipped", "reason": exc.detail})
                continue
            child_id = uuid7()
            key = file_key(file.owner_id, child_id)
            await self.store.put_file(key, dest, detected.content_type)
            child = File(
                id=child_id,
                owner_id=file.owner_id,
                storage_key=key,
                original_name=name,
                content_type=detected.content_type,
                detected_type=detected.file_type,
                size_bytes=size,
                sha256=hashlib.sha256(dest.read_bytes()).hexdigest(),
                status=FileStatus.UPLOADED,
                scan_status=ScanStatus.NOT_SCANNED,
                file_metadata={"archive_path": member.path},
                parent_file_id=file.id,
                expires_at=file.expires_at,
            )
            children.append((member.path, child))
            entries.append({"path": member.path, "status": "extracted", "file_id": str(child_id)})
        metadata = {
            "entries": entries,
            "extracted": len(children),
            "skipped": sum(1 for e in entries if e["status"] == "skipped"),
        }
        await self._finish(
            file.id,
            status=FileStatus.READY,
            scan_status=scan_status,
            scan_detail=scan_detail,
            metadata=metadata,
            children=children,
        )

    async def _finish(
        self,
        file_id: Any,
        *,
        status: FileStatus,
        scan_status: ScanStatus | None = None,
        scan_detail: str | None = None,
        error_code: str | None = None,
        error_message: str | None = None,
        detail: str | None = None,
        metadata: dict[str, Any] | None = None,
        text_key: str | None = None,
        chunks: list[tuple[int, str, dict[str, Any]]] | None = None,
        children: list[tuple[str, File]] | None = None,
    ) -> None:
        async with self.db.system_session() as session:
            file = await session.get(File, file_id, with_for_update=True)
            if file is None or file.deleted_at is not None:
                return
            if file.lease_owner != self.worker_id:
                log.warning("file.lease_lost", file_id=str(file_id))
                return
            file.status = status
            if scan_status is not None:
                file.scan_status = scan_status
            file.scan_detail = scan_detail or detail
            file.error_code, file.error_message = error_code, error_message
            if metadata is not None:
                file.file_metadata = metadata
            file.extracted_text_key = text_key
            file.lease_owner = None
            file.lease_expires_at = None
            file.processed_at = utcnow()
            if chunks is not None:
                await FileRepository(session).replace_chunks(file, chunks)
                preview = " ".join(c[1] for c in chunks[:20])[:20000]
                file.search = func.to_tsvector("english", f"{file.original_name} {preview}")
            else:
                file.search = func.to_tsvector("english", file.original_name)
            for entry_path, child in children or []:
                session.add(child)
                await session.flush()
                session.add(
                    ArchiveEntry(file_id=file.id, entry_path=entry_path, child_file_id=child.id)
                )
            await session.commit()
        log.info("file.processed", file_id=str(file_id), status=status.value)


async def run_forever(poll_interval: float = 2.0) -> None:
    settings = get_settings()
    configure_logging(settings.log_level, json=settings.log_json)
    db = Database(settings)
    processor = FileProcessor(db, build_object_store(settings), build_scanner(settings), settings)
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, stop.set)
    log.info("worker.started", worker_id=processor.worker_id)
    try:
        while not stop.is_set():
            worked = await processor.process_next()
            if not worked:
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(stop.wait(), timeout=poll_interval)
    finally:
        await db.dispose()
        log.info("worker.stopped")


if __name__ == "__main__":
    asyncio.run(run_forever())
