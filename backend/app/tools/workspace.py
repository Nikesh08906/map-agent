"""Task-scoped working storage for tools: input files, datasets and recorded computations."""

from __future__ import annotations

import hashlib
import json
import uuid
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from app.core.ids import uuid7
from app.core.states import FileStatus, FileType
from app.db.session import set_rls_user
from app.models import File
from app.repositories.files import FileRepository
from app.storage.base import ObjectNotFoundError, file_key
from app.tools.base import ToolError, ToolRuntime


class ColumnInfo(BaseModel):
    name: str
    kind: str


class DatasetRef(BaseModel):
    id: uuid.UUID
    name: str
    row_count: int
    column_count: int
    columns: list[ColumnInfo]
    source_file_id: uuid.UUID | None = None
    sheet: str | None = None
    parent_dataset_id: uuid.UUID | None = None
    truncated: bool = False


class Computation(BaseModel):
    """A recorded, re-runnable operation result. Claims cite ``id`` as evidence."""

    id: uuid.UUID
    dataset_id: uuid.UUID
    op: str
    spec: dict[str, Any]
    result: dict[str, Any]
    result_sha256: str
    description: str = Field(default="", max_length=500)


def result_digest(result: dict[str, Any]) -> str:
    return hashlib.sha256(
        json.dumps(result, sort_keys=True, separators=(",", ":"), default=str).encode()
    ).hexdigest()


class Workspace:
    def __init__(self, rt: ToolRuntime) -> None:
        self.rt = rt
        self._prefix = f"users/{rt.owner_id}/tasks/{rt.task_id}/work"

    # --- input files ---

    async def input_file(self, file_id: uuid.UUID) -> File:
        """The file, if this node may read it: owned by the user, attached to the task, ready."""
        if file_id not in self.rt.allowed_file_ids:
            raise ToolError("file_not_allowed", "That file isn't attached to this task.")
        async with self.rt.db.sessionmaker() as session:
            set_rls_user(session, self.rt.owner_id)
            file = await FileRepository(session).get_owned(self.rt.owner_id, file_id)
        if file is None:
            raise ToolError("file_not_found", "File not found.")
        if file.status is not FileStatus.READY:
            raise ToolError("file_not_ready", f"File {file.original_name!r} is not ready.")
        return file

    async def download_input(self, file: File) -> Path:
        target = self.rt.scratch / f"input-{file.id}"
        if not target.exists():
            try:
                await self.rt.store.download_to(file_key(file.owner_id, file.id), target)
            except ObjectNotFoundError:
                raise ToolError("file_missing", "The file's stored data is missing.") from None
        return target

    # --- JSON and dataset objects ---

    def dataset_key(self, dataset_id: uuid.UUID) -> str:
        return f"{self._prefix}/datasets/{dataset_id}.parquet"

    async def _get_json(self, key: str) -> dict[str, Any]:
        try:
            chunks = [c async for c in self.rt.store.stream(key)]
        except ObjectNotFoundError:
            raise ToolError("not_found", "Referenced item not found in this task.") from None
        data: dict[str, Any] = json.loads(b"".join(chunks))
        return data

    async def _put_json(self, key: str, data: BaseModel) -> None:
        await self.rt.store.put_bytes(key, data.model_dump_json().encode(), "application/json")

    async def save_dataset(self, local: Path, ref: DatasetRef) -> None:
        await self.rt.store.put_file(
            self.dataset_key(ref.id), local, "application/vnd.apache.parquet"
        )
        await self._put_json(f"{self._prefix}/datasets/{ref.id}.json", ref)

    async def dataset(self, dataset_id: uuid.UUID) -> DatasetRef:
        return DatasetRef.model_validate(
            await self._get_json(f"{self._prefix}/datasets/{dataset_id}.json")
        )

    async def dataset_path(self, dataset_id: uuid.UUID) -> Path:
        target = self.rt.scratch / f"dataset-{dataset_id}.parquet"
        if not target.exists():
            await self.dataset(dataset_id)  # raises not_found for unknown/foreign ids
            await self.rt.store.download_to(self.dataset_key(dataset_id), target)
        return target

    async def record_computation(
        self,
        dataset_id: uuid.UUID,
        op: str,
        spec: BaseModel,
        result: dict[str, Any],
        description: str,
    ) -> Computation:
        comp = Computation(
            id=uuid7(),
            dataset_id=dataset_id,
            op=op,
            spec=spec.model_dump(mode="json"),
            result=result,
            result_sha256=result_digest(result),
            description=description[:500],
        )
        await self._put_json(f"{self._prefix}/computations/{comp.id}.json", comp)
        return comp

    async def computation(self, computation_id: uuid.UUID) -> Computation:
        return Computation.model_validate(
            await self._get_json(f"{self._prefix}/computations/{computation_id}.json")
        )

    # --- charts (Phase 7 publishes the ones in the final result as artifacts) ---

    def chart_key(self, chart_id: uuid.UUID) -> str:
        return f"{self._prefix}/charts/{chart_id}.svg"

    async def save_chart(self, chart_id: uuid.UUID, svg: str, meta: BaseModel) -> None:
        await self.rt.store.put_bytes(self.chart_key(chart_id), svg.encode(), "image/svg+xml")
        await self._put_json(f"{self._prefix}/charts/{chart_id}.json", meta)

    async def chart_svg(self, chart_id: uuid.UUID) -> str:
        try:
            chunks = [c async for c in self.rt.store.stream(self.chart_key(chart_id))]
        except ObjectNotFoundError:
            raise ToolError("not_found", "Referenced item not found in this task.") from None
        return b"".join(chunks).decode()


TABULAR = frozenset({FileType.CSV, FileType.XLSX, FileType.JSON})


class WorkspaceCheckpoints:
    """Node checkpoints in task storage (``work/nodes/<node>/<key>.json``)."""

    def __init__(self, rt: ToolRuntime) -> None:
        if rt.node_id is None:
            raise ValueError("checkpoints need a node id")
        self._ws = Workspace(rt)
        self._prefix = f"{self._ws._prefix}/nodes/{rt.node_id}"

    async def get(self, key: str) -> dict[str, Any] | None:
        try:
            return await self._ws._get_json(f"{self._prefix}/{key}.json")
        except ToolError:
            return None

    async def put(self, key: str, value: dict[str, Any]) -> None:
        await self._ws.rt.store.put_bytes(
            f"{self._prefix}/{key}.json", json.dumps(value).encode(), "application/json"
        )
