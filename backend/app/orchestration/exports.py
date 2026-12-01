"""Export jobs: render a delivered result into PDF, DOCX, CSV or JSON files.

Jobs are rows in ``exports``, claimed with a lease like workflow steps, so a crashed worker's
job is picked up again and a job that keeps crashing fails after ``max_attempts``. PDF and
DOCX rendering runs in an isolated subprocess. Files are stored next to the result and
recorded as artifacts; on-demand exports expire after ``retention`` and are swept.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import socket
import tempfile
import uuid
from dataclasses import dataclass, field
from datetime import timedelta
from pathlib import Path
from typing import Any, Literal

from sqlalchemy import select

from app.core.clock import utcnow
from app.core.config import Settings
from app.core.ids import uuid7
from app.core.states import ArtifactKind, ExportStatus, NodeStatus
from app.db.session import Database
from app.models import (
    AgentOutput,
    Artifact,
    Export,
    Result,
    Task,
    Workflow,
    WorkflowEvent,
    WorkflowNode,
)
from app.observability.logging import get_logger
from app.repositories.exports import ExportRepository
from app.storage.base import ObjectNotFoundError, ObjectStore
from app.tools.export.assets import ChartAsset
from app.tools.export.data import computation_csv, computations_json
from app.tools.export.render import RenderError, render_isolated

log = get_logger("exports")

FORMATS = ("pdf", "docx", "csv", "json")


class ExportFailedError(Exception):
    pass


@dataclass(frozen=True, slots=True)
class FileOut:
    kind: ArtifactKind
    filename: str
    content_type: str
    data: bytes


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:40] or "table"


@dataclass
class ExportRunner:
    db: Database
    store: ObjectStore
    settings: Settings
    scratch_root: Path = field(default_factory=lambda: Path(tempfile.gettempdir()))
    worker_id: str = field(default_factory=lambda: f"{socket.gethostname()}:{os.getpid()}")
    lease: timedelta = timedelta(minutes=5)
    max_attempts: int = 3
    retention: timedelta = timedelta(days=30)

    async def run_one(self) -> bool:
        now = utcnow()
        async with self.db.system_session() as session, session.begin():
            repo = ExportRepository(session)
            for stuck in await repo.exhausted(now, self.max_attempts):
                self._finish(session, stuck, ExportStatus.FAILED, error="Rendering kept crashing.")
            export = await repo.claim_next(self.worker_id, now, self.lease, self.max_attempts)
            if export is None:
                return False
            export_id = export.id
        try:
            files = await self._produce(export_id)
        except (ExportFailedError, RenderError) as exc:
            message = exc.message if isinstance(exc, RenderError) else str(exc)
            await self._close(export_id, ExportStatus.FAILED, error=message)
            return True
        except Exception:  # unexpected: retried while attempts remain
            log.exception("export.error", export_id=str(export_id))
            await self._close(export_id, None, error="Unexpected error while rendering.")
            return True
        await self._store(export_id, files)
        return True

    # ------------------------------------------------------------------ produce

    async def _read(self, key: str) -> bytes:
        return b"".join([c async for c in self.store.stream(key)])

    async def _read_json(self, key: str) -> dict[str, Any] | None:
        try:
            value: dict[str, Any] = json.loads(await self._read(key))
        except ObjectNotFoundError:
            return None
        return value

    async def _produce(self, export_id: uuid.UUID) -> list[FileOut]:
        async with self.db.system_session() as session:
            export = await session.get(Export, export_id)
            result = await session.get(Result, export.result_id) if export else None
            task = await session.get(Task, result.task_id) if result else None
        if export is None or result is None or task is None:
            raise ExportFailedError("The result no longer exists.")
        if not result.delivered:
            raise ExportFailedError("Only delivered results can be exported.")
        work = f"users/{result.owner_id}/tasks/{task.id}/work"
        doc = result.report
        if export.format in ("pdf", "docx"):
            charts: dict[str, ChartAsset] = {}
            for section in doc.get("sections", []):
                for chart_id in section.get("charts", []):
                    try:
                        svg = (await self._read(f"{work}/charts/{chart_id}.svg")).decode()
                    except ObjectNotFoundError:
                        continue
                    meta = await self._read_json(f"{work}/charts/{chart_id}.json") or {}
                    title = str(meta.get("spec", {}).get("title", ""))
                    charts[str(chart_id)] = ChartAsset(str(chart_id), title, svg)
            kind: Literal["pdf", "docx"] = "pdf" if export.format == "pdf" else "docx"
            data = await render_isolated(
                kind,
                doc,
                charts,
                domain=task.domain.value if task.domain else None,
                generated_at=utcnow(),
                scratch_root=self.scratch_root,
            )
            if kind == "pdf":
                return [FileOut(ArtifactKind.REPORT_PDF, "report.pdf", "application/pdf", data)]
            return [
                FileOut(
                    ArtifactKind.REPORT_DOCX,
                    "report.docx",
                    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                    data,
                )
            ]
        # csv / json: the tables the report cites first, then every other table the run's
        # (non-superseded) steps computed.
        cited = [
            str(ev["ref"])
            for src in doc.get("sources", [])
            for ev in src.get("evidence", [])
            if ev.get("kind") == "computation"
        ]
        ids = list(dict.fromkeys(cited + await self._run_computations(result.workflow_id)))
        computations = [
            c for i in ids if (c := await self._read_json(f"{work}/computations/{i}.json"))
        ]
        if not computations:
            raise ExportFailedError("This run computed no tables to export.")
        if export.format == "json":
            data = computations_json(computations, result_id=str(result.id))
            return [FileOut(ArtifactKind.DATASET_JSON, "data.json", "application/json", data)]
        files = []
        for n, comp in enumerate(computations, 1):
            csv_bytes = computation_csv(comp)
            if csv_bytes is not None:
                name = f"table-{n}-{_slug(str(comp.get('description') or comp.get('op', '')))}.csv"
                files.append(FileOut(ArtifactKind.DATASET_CSV, name, "text/csv", csv_bytes))
        if not files:
            raise ExportFailedError("None of this run's computations is a table.")
        return files

    async def _run_computations(self, workflow_id: uuid.UUID) -> list[str]:
        async with self.db.system_session() as session:
            workflow = await session.get(Workflow, workflow_id)
            superseded = set((workflow.plan or {}).get("superseded", [])) if workflow else set()
            rows = await session.execute(
                select(WorkflowNode.key, AgentOutput.payload)
                .join(AgentOutput, AgentOutput.id == WorkflowNode.output_id)
                .where(
                    WorkflowNode.workflow_id == workflow_id,
                    WorkflowNode.status == NodeStatus.COMPLETED,
                )
                .order_by(WorkflowNode.created_at)
            )
            return [
                str(c["id"])
                for key, payload in rows.all()
                if key not in superseded
                for c in payload.get("computations", [])
                if isinstance(c, dict) and "id" in c
            ]

    # ------------------------------------------------------------------ finish

    async def _store(self, export_id: uuid.UUID, files: list[FileOut]) -> None:
        async with self.db.system_session() as session, session.begin():
            export = await session.get(Export, export_id, with_for_update=True)
            result = await session.get(Result, export.result_id) if export else None
            if export is None or result is None:  # pragma: no cover
                return
            if export.status is not ExportStatus.RUNNING or export.lease_owner != self.worker_id:
                return  # lease lost; another worker redoes it
            expires = utcnow() + self.retention if export.on_demand else None
            ids = []
            for f in files:
                key = (
                    f"users/{result.owner_id}/tasks/{result.task_id}/results/{result.id}"
                    f"/exports/{export.id}/{f.filename}"
                )
                await self.store.put_bytes(key, f.data, f.content_type)
                artifact = Artifact(
                    id=uuid7(),
                    owner_id=result.owner_id,
                    task_id=result.task_id,
                    workflow_id=result.workflow_id,
                    result_id=result.id,
                    kind=f.kind,
                    storage_key=key,
                    filename=f.filename,
                    content_type=f.content_type,
                    size_bytes=len(f.data),
                    sha256=hashlib.sha256(f.data).hexdigest(),
                    expires_at=expires,
                )
                session.add(artifact)
                ids.append(str(artifact.id))
            export.artifact_ids = ids
            self._finish(session, export, ExportStatus.DONE, workflow_id=result.workflow_id)
        log.info("export.done", export_id=str(export_id), files=len(files))

    async def _close(
        self, export_id: uuid.UUID, status: ExportStatus | None, *, error: str
    ) -> None:
        async with self.db.system_session() as session, session.begin():
            export = await session.get(Export, export_id, with_for_update=True)
            if export is None or export.lease_owner != self.worker_id:
                return
            result = await session.get(Result, export.result_id)
            if status is None:
                if export.attempts < self.max_attempts:
                    export.status = ExportStatus.PENDING
                    export.error = error
                    export.lease_owner = export.lease_expires_at = None
                    return
                status = ExportStatus.FAILED
            self._finish(
                session,
                export,
                status,
                error=error,
                workflow_id=result.workflow_id if result else None,
            )

    def _finish(
        self,
        session: Any,
        export: Export,
        status: ExportStatus,
        *,
        error: str | None = None,
        workflow_id: uuid.UUID | None = None,
    ) -> None:
        export.status = status
        export.error = error[:2000] if error else None
        export.finished_at = utcnow()
        export.lease_owner = export.lease_expires_at = None
        if workflow_id is not None:
            session.add(
                WorkflowEvent(
                    workflow_id=workflow_id,
                    owner_id=export.owner_id,
                    type="export.ready" if status is ExportStatus.DONE else "export.failed",
                    payload={
                        "export_id": str(export.id),
                        "format": export.format,
                        **({"error": export.error} if export.error else {}),
                        "at": utcnow().isoformat(),
                    },
                )
            )

    # ------------------------------------------------------------------ retention

    async def sweep(self) -> bool:
        """Delete files of on-demand exports past their expiry; their jobs become EXPIRED."""
        now = utcnow()
        async with self.db.system_session() as session, session.begin():
            repo = ExportRepository(session)
            expired = await repo.expired_artifacts(now)
            if not expired:
                return False
            for export in await repo.for_artifacts([a.id for a in expired]):
                export.status = ExportStatus.EXPIRED
                export.artifact_ids = []
            for artifact in expired:
                with contextlib.suppress(ObjectNotFoundError):
                    await self.store.delete(artifact.storage_key)
                await session.delete(artifact)
            log.info("exports.swept", artifacts=len(expired))
            return True


def enqueue(session: Any, result: Result, formats: list[str], *, on_demand: bool) -> list[Export]:
    jobs = [
        Export(
            id=uuid7(),
            owner_id=result.owner_id,
            task_id=result.task_id,
            result_id=result.id,
            format=fmt,
            status=ExportStatus.PENDING,
            on_demand=on_demand,
            attempts=0,
            artifact_ids=[],
        )
        for fmt in dict.fromkeys(formats)
        if fmt in FORMATS
    ]
    for job in jobs:
        session.add(job)
    return jobs
