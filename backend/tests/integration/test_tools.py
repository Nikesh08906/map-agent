"""Tools against real Postgres, storage and the isolated data runner."""

from __future__ import annotations

import uuid
from pathlib import Path

import pytest

from app.storage.base import ObjectStore
from app.tools.base import ToolError, ToolNotAllowedError
from app.tools.data.specs import AggregateSpec, CleanSpec, Metric
from app.tools.data_tools import (
    AggregateInput,
    AggregateTool,
    CleanInput,
    CleanTool,
    ProfileTool,
    ReadTabularInput,
    ReadTabularTool,
    RecomputeInput,
    RecomputeTool,
)
from app.tools.document_tools import (
    ImageMetaInput,
    ImageMetaTool,
    KnowledgeSearchInput,
    KnowledgeSearchTool,
    ReadDocumentInput,
    ReadDocumentTool,
)
from app.tools.workspace import Workspace
from tests.conftest import MakeToolEnv, SignUp
from tests.fixtures.samples import SALES_CSV, docx_bytes, pdf_bytes, png_bytes


def _id(env: object, name: str) -> uuid.UUID:
    return uuid.UUID(env.file_ids[name])  # type: ignore[attr-defined]


async def test_tabular_pipeline_and_recompute(tool_env: MakeToolEnv) -> None:
    env = await tool_env({"sales.csv": SALES_CSV})
    loaded = await env.tools.invoke(
        ReadTabularTool, ReadTabularInput(file_id=_id(env, "sales.csv"))
    )
    assert loaded.dataset.row_count == 8
    assert [c.name for c in loaded.dataset.columns][:2] == ["date", "region"]

    profile = await env.tools.call(ProfileTool.name, {"dataset_id": str(loaded.dataset.id)})
    assert profile.profile["duplicate_rows"] == 1  # type: ignore[attr-defined]

    cleaned = await env.tools.invoke(
        CleanTool,
        CleanInput(dataset_id=loaded.dataset.id, spec=CleanSpec(drop_duplicates=True)),
    )
    assert cleaned.dataset.row_count == 7
    assert cleaned.dataset.parent_dataset_id == loaded.dataset.id
    # The original dataset is kept unchanged.
    again = await env.tools.call(ProfileTool.name, {"dataset_id": str(loaded.dataset.id)})
    assert again.profile["row_count"] == 8  # type: ignore[attr-defined]

    comp = (
        await env.tools.invoke(
            AggregateTool,
            AggregateInput(
                dataset_id=cleaned.dataset.id,
                spec=AggregateSpec(
                    group_by=["region"], metrics=[Metric(column="revenue", fn="sum")]
                ),
                description="Revenue by region",
            ),
        )
    ).computation
    assert comp.result["rows"][0] == {"region": "East", "sum_revenue": 5000}

    check = await env.tools.invoke(RecomputeTool, RecomputeInput(computation_id=comp.id))
    assert check.matches


async def test_recompute_detects_changed_data(tool_env: MakeToolEnv) -> None:
    env = await tool_env({"sales.csv": SALES_CSV})
    loaded = await env.tools.invoke(
        ReadTabularTool, ReadTabularInput(file_id=_id(env, "sales.csv"))
    )
    comp = (
        await env.tools.invoke(
            AggregateTool,
            AggregateInput(
                dataset_id=loaded.dataset.id,
                spec=AggregateSpec(metrics=[Metric(column="revenue", fn="sum")]),
            ),
        )
    ).computation
    # Overwrite the stored dataset with different data, as a tampering/corruption check.
    other = await env.tools.invoke(
        CleanTool,
        CleanInput(dataset_id=loaded.dataset.id, spec=CleanSpec(drop_duplicates=True)),
    )
    ws = Workspace(env.runtime)
    store: ObjectStore = env.runtime.store
    tmp = Path(env.runtime.scratch) / "swap.parquet"
    await store.download_to(ws.dataset_key(other.dataset.id), tmp)
    await store.put_file(ws.dataset_key(loaded.dataset.id), tmp, "application/octet-stream")
    (Path(env.runtime.scratch) / f"dataset-{loaded.dataset.id}.parquet").unlink()
    check = await env.tools.invoke(RecomputeTool, RecomputeInput(computation_id=comp.id))
    assert not check.matches


async def test_file_access_is_limited_to_the_task(tool_env: MakeToolEnv, sign_up: SignUp) -> None:
    env = await tool_env({"sales.csv": SALES_CSV, "report.pdf": pdf_bytes()})
    with pytest.raises(ToolError) as info:
        await env.tools.invoke(ReadTabularTool, ReadTabularInput(file_id=uuid.uuid4()))
    assert info.value.code == "file_not_allowed"

    with pytest.raises(ToolError) as info:
        await env.tools.invoke(ReadTabularTool, ReadTabularInput(file_id=_id(env, "report.pdf")))
    assert info.value.code == "not_tabular"

    # Another user's file, even if its id were in the allow-list, is not found.
    other = await tool_env({"theirs.csv": SALES_CSV}, await sign_up("eve@example.com"))
    env.runtime.allowed_file_ids = env.runtime.allowed_file_ids | {_id(other, "theirs.csv")}
    with pytest.raises(ToolError) as info:
        await env.tools.invoke(ReadTabularTool, ReadTabularInput(file_id=_id(other, "theirs.csv")))
    assert info.value.code == "file_not_found"

    # Datasets of another task/user are not reachable either.
    theirs = await other.tools.invoke(
        ReadTabularTool, ReadTabularInput(file_id=_id(other, "theirs.csv"))
    )
    with pytest.raises(ToolError) as info:
        await env.tools.call(ProfileTool.name, {"dataset_id": str(theirs.dataset.id)})
    assert info.value.code == "not_found"


async def test_read_document_pages_and_spans(tool_env: MakeToolEnv) -> None:
    env = await tool_env(
        {"report.pdf": pdf_bytes("Quarterly revenue grew strongly"), "memo.docx": docx_bytes()}
    )
    pdf = await env.tools.invoke(
        ReadDocumentTool, ReadDocumentInput(file_id=_id(env, "report.pdf"))
    )
    assert pdf.file_type == "PDF"
    assert any("Quarterly revenue" in c.text for c in pdf.chunks)
    assert pdf.chunks[0].span.get("page") == 1
    assert pdf.next_chunk is None
    docx = await env.tools.invoke(
        ReadDocumentTool, ReadDocumentInput(file_id=_id(env, "memo.docx"))
    )
    assert docx.chunks


async def test_knowledge_search_is_scoped(tool_env: MakeToolEnv, sign_up: SignUp) -> None:
    env = await tool_env({"report.pdf": pdf_bytes("Quarterly revenue grew strongly")})
    await tool_env(
        {"secret.pdf": pdf_bytes("Quarterly revenue collapsed badly")},
        await sign_up("eve@example.com"),
    )
    found = await env.tools.invoke(
        KnowledgeSearchTool, KnowledgeSearchInput(query="quarterly revenue")
    )
    assert len(found.hits) == 1
    assert "grew" in found.hits[0].text
    assert "«" in found.hits[0].excerpt
    with pytest.raises(ToolError):
        await env.tools.invoke(
            KnowledgeSearchTool,
            KnowledgeSearchInput(query="revenue", file_ids=[uuid.uuid4()]),
        )


async def test_image_metadata_only(tool_env: MakeToolEnv) -> None:
    env = await tool_env({"chart.png": png_bytes(4, 3)})
    meta = await env.tools.invoke(ImageMetaTool, ImageMetaInput(file_id=_id(env, "chart.png")))
    assert meta.metadata["width"] == 4
    with pytest.raises(ToolError) as info:
        await env.tools.invoke(ReadDocumentTool, ReadDocumentInput(file_id=_id(env, "chart.png")))
    assert info.value.code == "no_text"


async def test_allow_list_is_enforced(tool_env: MakeToolEnv) -> None:
    env = await tool_env({"sales.csv": SALES_CSV})
    narrow = env.context(allowed=frozenset({ReadTabularTool.name}))
    with pytest.raises(ToolNotAllowedError):
        await narrow.call(ProfileTool.name, {"dataset_id": str(uuid.uuid4())})
    with pytest.raises(ToolNotAllowedError):
        await narrow.call("shell.exec", {})
