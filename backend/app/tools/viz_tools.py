"""viz.render: draw a chart from a recorded computation's table, never from model numbers."""

from __future__ import annotations

import hashlib
import uuid
from typing import Any, ClassVar

from pydantic import BaseModel, ConfigDict

from app.core.ids import uuid7
from app.core.states import ToolRisk
from app.tools.base import Tool, ToolError, ToolRuntime
from app.tools.viz.render import ChartError, ChartSpec, prepare, render_svg, vega_lite
from app.tools.workspace import Workspace


class RenderInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    computation_id: uuid.UUID
    spec: ChartSpec


class ChartRef(BaseModel):
    id: uuid.UUID
    computation_id: uuid.UUID
    spec: ChartSpec
    points: int
    skipped_rows: int
    svg_sha256: str
    vega_lite: dict[str, Any]


class RenderTool(Tool[RenderInput, ChartRef]):
    name: ClassVar[str] = "viz.render"
    description: ClassVar[str] = (
        "Draw a bar, line or scatter chart (monochrome SVG plus a Vega-Lite spec) from the "
        "table of a recorded computation."
    )
    risk: ClassVar[ToolRisk] = ToolRisk.COMPUTE
    input_model = RenderInput
    output_model = ChartRef

    async def run(self, inp: RenderInput, rt: ToolRuntime) -> ChartRef:
        ws = Workspace(rt)
        comp = await ws.computation(inp.computation_id)
        columns, rows = comp.result.get("columns"), comp.result.get("rows")
        if not isinstance(columns, list) or not isinstance(rows, list):
            raise ToolError("not_a_table", "That computation's result is not a table.")
        try:
            prepared = prepare(inp.spec, [str(c) for c in columns], rows)
        except ChartError as exc:
            raise ToolError("bad_chart", str(exc)) from None
        svg = render_svg(inp.spec, prepared)
        ref = ChartRef(
            id=uuid7(),
            computation_id=comp.id,
            spec=inp.spec,
            points=len(prepared["points"]),
            skipped_rows=prepared["skipped"],
            svg_sha256=hashlib.sha256(svg.encode()).hexdigest(),
            vega_lite=vega_lite(inp.spec, prepared),
        )
        await ws.save_chart(ref.id, svg, ref)
        return ref
