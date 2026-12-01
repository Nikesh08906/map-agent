"""Results, their files (artifacts) with authorised downloads, and export jobs."""

from __future__ import annotations

import uuid
from typing import Annotated
from urllib.parse import quote

from fastapi import APIRouter, Query, status
from fastapi.responses import StreamingResponse

from app.api.deps import CurrentDep, MetaDep, SessionDep, StoreDep
from app.models import Artifact, Export
from app.repositories.pagination import encode_cursor
from app.schemas.common import Page
from app.schemas.results import (
    ArtifactOut,
    ExportIn,
    ExportOut,
    ResultOut,
    ResultSummaryOut,
    VerificationOut,
)
from app.services.results import ResultService, ResultView

results = APIRouter(prefix="/results", tags=["results"])
artifacts = APIRouter(prefix="/artifacts", tags=["results"])
exports = APIRouter(prefix="/exports", tags=["results"])


def artifact_out(a: Artifact) -> ArtifactOut:
    return ArtifactOut(
        id=a.id,
        result_id=a.result_id,
        kind=a.kind,
        filename=a.filename,
        content_type=a.content_type,
        size_bytes=a.size_bytes,
        sha256=a.sha256,
        expires_at=a.expires_at,
        created_at=a.created_at,
    )


def export_out(e: Export) -> ExportOut:
    return ExportOut(
        id=e.id,
        result_id=e.result_id,
        format=e.format,  # checked by a DB constraint
        status=e.status,
        on_demand=e.on_demand,
        artifact_ids=[uuid.UUID(i) for i in e.artifact_ids],
        error=e.error,
        created_at=e.created_at,
        finished_at=e.finished_at,
    )


def result_out(view: ResultView) -> ResultOut:
    r, v = view.result, view.verification
    return ResultOut(
        id=r.id,
        task_id=r.task_id,
        workflow_id=r.workflow_id,
        summary=r.summary,
        delivered=r.delivered,
        verification=VerificationOut(
            status=r.verification_status,
            round=v.round_no if v else None,
            checks=v.checks if v else [],
            criteria=v.issues if v else [],
            limitations=v.limitations if v else [],
        ),
        report=r.report,
        artifacts=[artifact_out(a) for a in view.artifacts],
        exports=[export_out(e) for e in view.exports],
        created_at=r.created_at,
    )


@results.get("", response_model=Page[ResultSummaryOut])
async def list_results(
    current: CurrentDep,
    session: SessionDep,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    cursor: str | None = None,
    include_undelivered: bool = False,
) -> Page[ResultSummaryOut]:
    rows = await ResultService(session).list_results(
        current.user.id, limit=limit, cursor=cursor, delivered_only=not include_undelivered
    )
    has_more = len(rows) > limit
    rows = rows[:limit]
    return Page[ResultSummaryOut](
        items=[
            ResultSummaryOut(
                id=r.id,
                task_id=r.task_id,
                task_title=title,
                title=str(r.report.get("title", "")),
                summary=r.summary,
                delivered=r.delivered,
                verification_status=r.verification_status,
                created_at=r.created_at,
            )
            for r, title in rows
        ],
        next_cursor=encode_cursor(rows[-1][0].created_at, rows[-1][0].id) if has_more else None,
    )


@results.get("/{result_id}", response_model=ResultOut)
async def get_result(result_id: uuid.UUID, current: CurrentDep, session: SessionDep) -> ResultOut:
    return result_out(await ResultService(session).get(current.user.id, result_id))


@artifacts.get("/{artifact_id}", response_model=ArtifactOut)
async def get_artifact(
    artifact_id: uuid.UUID, current: CurrentDep, session: SessionDep
) -> ArtifactOut:
    return artifact_out(await ResultService(session).artifact(current.user.id, artifact_id))


@artifacts.get(
    "/{artifact_id}/download",
    response_class=StreamingResponse,
    responses={200: {"content": {"application/octet-stream": {}}}},
)
async def download_artifact(
    artifact_id: uuid.UUID,
    current: CurrentDep,
    session: SessionDep,
    store: StoreDep,
    meta: MetaDep,
) -> StreamingResponse:
    download = await ResultService(session).download(current.user.id, artifact_id, store, meta)
    a = download.artifact
    ascii_name = a.filename.encode("ascii", "ignore").decode().replace('"', "") or "download"
    return StreamingResponse(
        download.chunks,
        media_type=a.content_type,
        headers={
            "Content-Disposition": f'attachment; filename="{ascii_name}"; '
            f"filename*=UTF-8''{quote(a.filename)}",
            "Content-Length": str(a.size_bytes),
            "X-Content-Type-Options": "nosniff",
            "Content-Security-Policy": "sandbox; default-src 'none'",
            "Cache-Control": "private, no-store",
            "ETag": f'"{a.sha256}"',
        },
    )


@exports.post("", status_code=status.HTTP_202_ACCEPTED, response_model=ExportOut)
async def request_export(
    body: ExportIn, current: CurrentDep, session: SessionDep, meta: MetaDep
) -> ExportOut:
    """Queue an export of a delivered result. Poll `GET /exports/{id}` (or watch the
    workflow's `export.ready` event); the files then appear in `artifact_ids`."""
    job = await ResultService(session).request_export(
        current.user.id, body.result_id, body.format, meta
    )
    return export_out(job)


@exports.get("/{export_id}", response_model=ExportOut)
async def get_export(export_id: uuid.UUID, current: CurrentDep, session: SessionDep) -> ExportOut:
    return export_out(await ResultService(session).export(current.user.id, export_id))
