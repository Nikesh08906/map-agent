from __future__ import annotations

import uuid
from typing import Annotated
from urllib.parse import quote

from fastapi import APIRouter, BackgroundTasks, Depends, Query, Request, UploadFile, status
from fastapi.responses import StreamingResponse

from app.api.deps import CurrentDep, MetaDep, SessionDep, SettingsDep
from app.core.states import FileStatus, FileType
from app.models import File
from app.repositories.files import FileRepository
from app.repositories.pagination import encode_cursor
from app.schemas.common import Page
from app.schemas.files import FileError, FileOut, SupportedType, SupportedTypesOut
from app.security.uploads import supported_types
from app.services.files import FileService
from app.storage.base import ObjectStore

router = APIRouter(prefix="/files", tags=["files"])


def get_store(request: Request) -> ObjectStore:
    store: ObjectStore = request.app.state.object_store
    return store


StoreDep = Annotated[ObjectStore, Depends(get_store)]


def to_out(file: File) -> FileOut:
    error = (
        FileError(code=file.error_code, message=file.error_message or "")
        if file.error_code
        else None
    )
    return FileOut(
        id=file.id,
        original_name=file.original_name,
        content_type=file.content_type,
        detected_type=file.detected_type,
        size_bytes=file.size_bytes,
        sha256=file.sha256,
        status=file.status,
        scan_status=file.scan_status,
        error=error,
        metadata=file.file_metadata,
        parent_file_id=file.parent_file_id,
        created_at=file.created_at,
        processed_at=file.processed_at,
    )


@router.get("/supported-types", response_model=SupportedTypesOut)
async def get_supported_types(settings: SettingsDep) -> SupportedTypesOut:
    return SupportedTypesOut(
        max_file_bytes=settings.max_upload_bytes,
        types=[SupportedType.model_validate(t) for t in supported_types()],
        archive_limits={
            "max_entries": settings.zip_max_entries,
            "max_total_uncompressed_bytes": settings.zip_max_total_uncompressed_bytes,
            "max_entry_bytes": settings.zip_max_entry_bytes,
        },
    )


@router.post("", status_code=status.HTTP_201_CREATED, response_model=FileOut)
async def upload_file(
    file: UploadFile,
    current: CurrentDep,
    session: SessionDep,
    settings: SettingsDep,
    store: StoreDep,
    meta: MetaDep,
) -> FileOut:
    service = FileService(session, settings, store)
    record = await service.upload(current.user.id, file.file, file.filename or "file", meta)
    return to_out(record)


@router.get("", response_model=Page[FileOut])
async def list_files(
    current: CurrentDep,
    session: SessionDep,
    settings: SettingsDep,
    store: StoreDep,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    cursor: str | None = None,
    status_filter: Annotated[FileStatus | None, Query(alias="status")] = None,
    file_type: Annotated[FileType | None, Query(alias="type")] = None,
    q: Annotated[str | None, Query(max_length=200)] = None,
) -> Page[FileOut]:
    rows = await FileRepository(session).list_owned(
        current.user.id,
        limit=limit,
        cursor=cursor,
        status=status_filter,
        file_type=file_type,
        query=q,
    )
    has_more = len(rows) > limit
    rows = rows[:limit]
    next_cursor = encode_cursor(rows[-1].created_at, rows[-1].id) if has_more else None
    return Page[FileOut](items=[to_out(r) for r in rows], next_cursor=next_cursor)


@router.get("/{file_id}", response_model=FileOut)
async def get_file(
    file_id: uuid.UUID,
    current: CurrentDep,
    session: SessionDep,
    settings: SettingsDep,
    store: StoreDep,
) -> FileOut:
    return to_out(await FileService(session, settings, store).get(current.user.id, file_id))


@router.get(
    "/{file_id}/content",
    response_class=StreamingResponse,
    responses={200: {"content": {"application/octet-stream": {}}}},
)
async def download_file(
    file_id: uuid.UUID,
    current: CurrentDep,
    session: SessionDep,
    settings: SettingsDep,
    store: StoreDep,
    meta: MetaDep,
) -> StreamingResponse:
    download = await FileService(session, settings, store).download(current.user.id, file_id, meta)
    name = download.file.original_name
    ascii_name = name.encode("ascii", "ignore").decode().replace('"', "") or "download"
    return StreamingResponse(
        download.chunks,
        media_type=download.file.content_type,
        headers={
            "Content-Disposition": f'attachment; filename="{ascii_name}"; '
            f"filename*=UTF-8''{quote(name)}",
            "Content-Length": str(download.file.size_bytes),
            "X-Content-Type-Options": "nosniff",
            "Content-Security-Policy": "sandbox; default-src 'none'",
            "Cache-Control": "private, no-store",
        },
    )


@router.delete("/{file_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_file(
    file_id: uuid.UUID,
    current: CurrentDep,
    session: SessionDep,
    settings: SettingsDep,
    store: StoreDep,
    meta: MetaDep,
    background: BackgroundTasks,
) -> None:
    key = await FileService(session, settings, store).delete(current.user.id, file_id, meta)
    # Runs after the response, i.e. after the deletion is committed. If it fails, the object
    # is left for the orphan sweeper (Phase 9) rather than losing the database record.
    background.add_task(store.delete, key)
