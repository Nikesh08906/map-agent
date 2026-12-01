"""Tabular data tools. All computation happens in the isolated data runner."""

from __future__ import annotations

import uuid
from pathlib import Path
from typing import Any, ClassVar

from pydantic import BaseModel, ConfigDict, Field

from app.core.ids import uuid7
from app.core.states import ToolRisk
from app.tools.base import Tool, ToolError, ToolRuntime
from app.tools.data.sandbox import DataRunError, run_data_op
from app.tools.data.specs import AggregateSpec, AnomalySpec, CleanSpec, QuerySpec, RankSpec
from app.tools.workspace import (
    TABULAR,
    ColumnInfo,
    Computation,
    DatasetRef,
    Workspace,
    result_digest,
)

MAX_ROWS = 1_000_000
DATA_MEMORY_MB = 1536


class _In(BaseModel):
    model_config = ConfigDict(extra="forbid")


async def _run(rt: ToolRuntime, op: str, source: Path, **kw: Any) -> dict[str, Any]:
    try:
        return await run_data_op(
            op,
            source,
            timeout_s=rt.settings.parser_timeout_seconds * 2,
            memory_mb=max(rt.settings.parser_memory_limit_mb, DATA_MEMORY_MB),
            **kw,
        )
    except DataRunError as exc:
        raise ToolError(exc.code, exc.message, retryable=exc.code == "timeout") from exc


def _ref_from_profile(profile: dict[str, Any], name: str, **extra: Any) -> DatasetRef:
    return DatasetRef(
        id=uuid7(),
        name=name,
        row_count=profile["row_count"],
        column_count=profile["column_count"],
        columns=[ColumnInfo(name=c["name"], kind=c["kind"]) for c in profile["columns"]],
        **extra,
    )


# --- file.read_tabular -----------------------------------------------------------------------


class ReadTabularInput(_In):
    file_id: uuid.UUID
    sheet: str | None = Field(default=None, max_length=200)
    max_rows: int = Field(default=MAX_ROWS, ge=1, le=MAX_ROWS)


class ReadTabularOutput(BaseModel):
    dataset: DatasetRef
    sheets: list[str]
    profile: dict[str, Any]


class ReadTabularTool(Tool[ReadTabularInput, ReadTabularOutput]):
    name: ClassVar[str] = "file.read_tabular"
    description: ClassVar[str] = "Load a CSV, XLSX sheet or JSON array of records as a dataset."
    risk: ClassVar[ToolRisk] = ToolRisk.READ_ONLY
    input_model = ReadTabularInput
    output_model = ReadTabularOutput

    async def run(self, inp: ReadTabularInput, rt: ToolRuntime) -> ReadTabularOutput:
        ws = Workspace(rt)
        file = await ws.input_file(inp.file_id)
        if file.detected_type not in TABULAR:
            raise ToolError("not_tabular", f"{file.original_name!r} is not a table file.")
        source = await ws.download_input(file)
        out = rt.scratch / f"load-{uuid7()}.parquet"
        result = await _run(
            rt,
            "load",
            source,
            spec={"sheet": inp.sheet, "max_rows": inp.max_rows},
            file_type=str(file.detected_type),
            output=out,
        )
        name = file.original_name + (f" [{result['sheet']}]" if result["sheet"] else "")
        ref = _ref_from_profile(
            result["profile"],
            name,
            source_file_id=file.id,
            sheet=result["sheet"],
            truncated=result["truncated"],
        )
        await ws.save_dataset(out, ref)
        return ReadTabularOutput(dataset=ref, sheets=result["sheets"], profile=result["profile"])


# --- data.profile / data.clean -----------------------------------------------------------------


class DatasetInput(_In):
    dataset_id: uuid.UUID


class ProfileOutput(BaseModel):
    dataset_id: uuid.UUID
    profile: dict[str, Any]


class ProfileTool(Tool[DatasetInput, ProfileOutput]):
    name: ClassVar[str] = "data.profile"
    description: ClassVar[str] = "Schema, types, missing values, duplicates and statistics."
    risk: ClassVar[ToolRisk] = ToolRisk.COMPUTE
    input_model = DatasetInput
    output_model = ProfileOutput

    async def run(self, inp: DatasetInput, rt: ToolRuntime) -> ProfileOutput:
        path = await Workspace(rt).dataset_path(inp.dataset_id)
        return ProfileOutput(dataset_id=inp.dataset_id, profile=await _run(rt, "profile", path))


class CleanInput(_In):
    dataset_id: uuid.UUID
    spec: CleanSpec


class CleanOutput(BaseModel):
    dataset: DatasetRef
    changes: list[str]
    profile: dict[str, Any]


class CleanTool(Tool[CleanInput, CleanOutput]):
    name: ClassVar[str] = "data.clean"
    description: ClassVar[str] = (
        "Trim text, convert types, fill or drop missing values, remove duplicates. "
        "Produces a new dataset; the original is kept."
    )
    risk: ClassVar[ToolRisk] = ToolRisk.COMPUTE
    input_model = CleanInput
    output_model = CleanOutput

    async def run(self, inp: CleanInput, rt: ToolRuntime) -> CleanOutput:
        ws = Workspace(rt)
        parent = await ws.dataset(inp.dataset_id)
        path = await ws.dataset_path(inp.dataset_id)
        out = rt.scratch / f"clean-{uuid7()}.parquet"
        result = await _run(rt, "clean", path, spec=inp.spec.model_dump(mode="json"), output=out)
        ref = _ref_from_profile(
            result["profile"],
            f"{parent.name} (cleaned)",
            source_file_id=parent.source_file_id,
            sheet=parent.sheet,
            parent_dataset_id=parent.id,
            truncated=parent.truncated,
        )
        await ws.save_dataset(out, ref)
        return CleanOutput(dataset=ref, changes=result["changes"], profile=result["profile"])


# --- recorded computations -----------------------------------------------------------------


class ComputationOutput(BaseModel):
    computation: Computation


async def _compute(
    rt: ToolRuntime, op: str, dataset_id: uuid.UUID, spec: BaseModel, description: str
) -> ComputationOutput:
    ws = Workspace(rt)
    path = await ws.dataset_path(dataset_id)
    result = await _run(rt, op, path, spec=spec.model_dump(mode="json"))
    comp = await ws.record_computation(dataset_id, op, spec, result, description)
    return ComputationOutput(computation=comp)


class AggregateInput(_In):
    dataset_id: uuid.UUID
    spec: AggregateSpec
    description: str = Field(default="", max_length=500)


class AggregateTool(Tool[AggregateInput, ComputationOutput]):
    name: ClassVar[str] = "data.aggregate"
    description: ClassVar[str] = "Group and aggregate (sum, mean, median, count, ...)."
    risk: ClassVar[ToolRisk] = ToolRisk.COMPUTE
    input_model = AggregateInput
    output_model = ComputationOutput

    async def run(self, inp: AggregateInput, rt: ToolRuntime) -> ComputationOutput:
        return await _compute(rt, "aggregate", inp.dataset_id, inp.spec, inp.description)


class RankInput(_In):
    dataset_id: uuid.UUID
    spec: RankSpec
    description: str = Field(default="", max_length=500)


class RankTool(Tool[RankInput, ComputationOutput]):
    name: ClassVar[str] = "data.rank"
    description: ClassVar[str] = "Top or bottom N rows or groups by a numeric column."
    risk: ClassVar[ToolRisk] = ToolRisk.COMPUTE
    input_model = RankInput
    output_model = ComputationOutput

    async def run(self, inp: RankInput, rt: ToolRuntime) -> ComputationOutput:
        return await _compute(rt, "rank", inp.dataset_id, inp.spec, inp.description)


class AnomalyInput(_In):
    dataset_id: uuid.UUID
    spec: AnomalySpec
    description: str = Field(default="", max_length=500)


class AnomalyTool(Tool[AnomalyInput, ComputationOutput]):
    name: ClassVar[str] = "data.anomalies"
    description: ClassVar[str] = "Flag outliers in a numeric column (IQR or z-score)."
    risk: ClassVar[ToolRisk] = ToolRisk.COMPUTE
    input_model = AnomalyInput
    output_model = ComputationOutput

    async def run(self, inp: AnomalyInput, rt: ToolRuntime) -> ComputationOutput:
        return await _compute(rt, "anomalies", inp.dataset_id, inp.spec, inp.description)


class QueryInput(_In):
    dataset_id: uuid.UUID
    spec: QuerySpec
    description: str = Field(default="", max_length=500)


class QueryTool(Tool[QueryInput, ComputationOutput]):
    name: ClassVar[str] = "data.query"
    description: ClassVar[str] = "Read-only filtered, sorted selection of rows."
    risk: ClassVar[ToolRisk] = ToolRisk.READ_ONLY
    input_model = QueryInput
    output_model = ComputationOutput

    async def run(self, inp: QueryInput, rt: ToolRuntime) -> ComputationOutput:
        return await _compute(rt, "query", inp.dataset_id, inp.spec, inp.description)


SPEC_MODELS: dict[str, type[BaseModel]] = {
    "aggregate": AggregateSpec,
    "rank": RankSpec,
    "anomalies": AnomalySpec,
    "query": QuerySpec,
}


class RecomputeInput(_In):
    computation_id: uuid.UUID


class RecomputeOutput(BaseModel):
    computation_id: uuid.UUID
    matches: bool
    recorded_sha256: str
    recomputed_sha256: str


class RecomputeTool(Tool[RecomputeInput, RecomputeOutput]):
    name: ClassVar[str] = "data.recompute"
    description: ClassVar[str] = "Re-run a recorded computation and check the result is identical."
    risk: ClassVar[ToolRisk] = ToolRisk.COMPUTE
    input_model = RecomputeInput
    output_model = RecomputeOutput

    async def run(self, inp: RecomputeInput, rt: ToolRuntime) -> RecomputeOutput:
        ws = Workspace(rt)
        comp = await ws.computation(inp.computation_id)
        spec = SPEC_MODELS[comp.op].model_validate(comp.spec)
        path = await ws.dataset_path(comp.dataset_id)
        result = await _run(rt, comp.op, path, spec=spec.model_dump(mode="json"))
        digest = result_digest(result)
        return RecomputeOutput(
            computation_id=comp.id,
            matches=digest == comp.result_sha256,
            recorded_sha256=comp.result_sha256,
            recomputed_sha256=digest,
        )


class GetComputationTool(Tool[RecomputeInput, ComputationOutput]):
    name: ClassVar[str] = "data.get_computation"
    description: ClassVar[str] = "Read a recorded computation: what was computed and its result."
    risk: ClassVar[ToolRisk] = ToolRisk.READ_ONLY
    input_model = RecomputeInput
    output_model = ComputationOutput

    async def run(self, inp: RecomputeInput, rt: ToolRuntime) -> ComputationOutput:
        return ComputationOutput(computation=await Workspace(rt).computation(inp.computation_id))
