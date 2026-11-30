"""Visualization Agent: chooses charts for recorded computations; code draws them.

The model only picks a chart type and columns per table. ``viz.render`` validates the columns
against the real computation and draws from its stored rows, so every plotted number is one
that pandas computed.
"""

from __future__ import annotations

import json
import uuid
from typing import Any, ClassVar

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.agents.base import Agent, AgentContext, AgentInputError
from app.agents.contracts import AgentOutputBase, Claim, Evidence
from app.agents.visualization import prompts
from app.core.states import AgentRole
from app.providers.types import Message
from app.tools.base import ToolError
from app.tools.data_tools import GetComputationTool, RecomputeInput
from app.tools.viz.render import ChartSpec
from app.tools.viz_tools import ChartRef, RenderInput, RenderTool
from app.tools.workspace import Computation

SAMPLE_ROWS = 8
Table = tuple[Computation, list[Any], list[dict[str, Any]]]


class VisualizationAgentInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    objective: str = Field(min_length=3, max_length=4000)
    computation_ids: list[uuid.UUID] = Field(min_length=1, max_length=20)
    max_charts: int = Field(default=3, ge=1, le=8)


class ProposedChart(BaseModel):
    table: int  # the N of [TN]
    type: str
    x: str
    y: list[str]
    title: str = ""
    sort: str = "none"
    horizontal: bool = False


class ChartPlan(BaseModel):
    charts: list[ProposedChart] = Field(default_factory=list, max_length=8)


class VisualizationAgentOutput(AgentOutputBase):
    charts: list[ChartRef]


class VisualizationAgent(Agent[VisualizationAgentInput, VisualizationAgentOutput]):
    role: ClassVar[AgentRole] = AgentRole.VISUALIZATION
    name: ClassVar[str] = "Visualization Agent"
    description: ClassVar[str] = (
        "Chooses charts for computed results and draws them from the computed tables "
        "(black-and-white SVG, plus an interactive spec)."
    )
    version: ClassVar[str] = "1.0.0"
    allowed_tools: ClassVar[frozenset[str]] = frozenset({GetComputationTool.name, RenderTool.name})
    input_model = VisualizationAgentInput
    output_model = VisualizationAgentOutput

    async def run(
        self, inp: VisualizationAgentInput, ctx: AgentContext
    ) -> VisualizationAgentOutput:
        warnings: list[str] = []
        tables: list[Table] = []
        for cid in dict.fromkeys(inp.computation_ids):
            ctx.cancel.check()
            comp = (
                await ctx.tools.invoke(GetComputationTool, RecomputeInput(computation_id=cid))
            ).computation
            columns, rows = comp.result.get("columns"), comp.result.get("rows")
            if not isinstance(columns, list) or not isinstance(rows, list):
                warnings.append(f"Computation {comp.id} is not a table; not charted.")
                continue
            tables.append((comp, columns, rows))
        if not tables:
            raise AgentInputError("None of the computations is a table that can be charted.")

        plan = await self._plan(inp, ctx, tables)
        charts: list[ChartRef] = []
        claims: list[Claim] = []
        for proposal in plan.charts[: inp.max_charts]:
            if not 1 <= proposal.table <= len(tables):
                warnings.append(f"Skipped a chart for unknown table T{proposal.table}.")
                continue
            comp = tables[proposal.table - 1][0]
            try:
                spec = ChartSpec.model_validate(proposal.model_dump(exclude={"table"}))
            except ValidationError as exc:
                warnings.append(f"Skipped an invalid chart for T{proposal.table}: {_first(exc)}")
                continue
            ctx.cancel.check()
            try:
                chart = await ctx.tools.invoke(
                    RenderTool, RenderInput(computation_id=comp.id, spec=spec)
                )
            except ToolError as exc:
                if exc.code not in ("bad_chart", "not_a_table"):
                    raise
                warnings.append(f"Skipped chart {spec.title or spec.type!r}: {exc.message}")
                continue
            charts.append(chart)
            if chart.skipped_rows:
                warnings.append(
                    f"Chart {spec.title!r} left out {chart.skipped_rows} row(s) without numbers."
                )
            claims.append(
                Claim(
                    text=f"Chart {spec.title or spec.type!r} plots {', '.join(spec.y)} by "
                    f"{spec.x} ({chart.points} points) from computation {comp.id}.",
                    evidence=[
                        Evidence(kind="computation", ref=str(comp.id), excerpt=comp.description)
                    ],
                    confidence="verified",
                )
            )
        return VisualizationAgentOutput(
            summary=f"Drew {len(charts)} chart(s).",
            claims=claims,
            warnings=warnings,
            limitations=[] if charts else ["No chart could be drawn from these results."],
            charts=charts,
        )

    async def _plan(
        self, inp: VisualizationAgentInput, ctx: AgentContext, tables: list[Table]
    ) -> ChartPlan:
        saved = await ctx.checkpoints.get("viz-plan")
        if saved is not None:
            return ChartPlan.model_validate(saved)
        listing = json.dumps(
            [
                {
                    "n": f"T{i + 1}",
                    "description": comp.description,
                    "columns": columns,
                    "row_count": len(rows),
                    "rows": rows[:SAMPLE_ROWS],
                }
                for i, (comp, columns, rows) in enumerate(tables)
            ],
            ensure_ascii=False,
            default=str,
        )
        ctx.cancel.check()
        plan = (
            await ctx.llm.structured(
                self.role,
                [
                    Message("system", prompts.SYSTEM),
                    Message("user", prompts.chart_prompt(inp.objective, listing, inp.max_charts)),
                ],
                ChartPlan,
            )
        ).value
        await ctx.checkpoints.put("viz-plan", plan.model_dump(mode="json"))
        return plan


def _first(exc: ValidationError) -> str:
    err = exc.errors()[0]
    return f"{'.'.join(str(p) for p in err['loc'])}: {err['msg']}"[:200]
