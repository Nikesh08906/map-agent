"""Data Agent: loads tabular files, profiles and cleans them, and runs typed computations.

The model only picks operations from a menu; pandas (in the isolated runner) computes every
number, and the claims are written from those results by code, so figures can't be invented.
"""

from __future__ import annotations

import json
import uuid
from typing import Any, ClassVar

from pydantic import BaseModel, ConfigDict, Field

from app.agents.base import Agent, AgentContext, AgentInputError
from app.agents.contracts import AgentOutputBase, Claim, Evidence
from app.agents.data import prompts
from app.core.states import AgentRole
from app.providers.types import Message
from app.tools.base import ToolError
from app.tools.data.specs import AggregateSpec, AnomalySpec, CleanSpec, RankSpec
from app.tools.data_tools import (
    AggregateInput,
    AggregateTool,
    AnomalyInput,
    AnomalyTool,
    CleanInput,
    CleanTool,
    ProfileTool,
    QueryTool,
    RankInput,
    RankTool,
    ReadTabularInput,
    ReadTabularTool,
    RecomputeTool,
)
from app.tools.workspace import Computation, DatasetRef

MAX_SHEETS = 5
PROMPT_SAMPLE_ROWS = 3


class DataAgentInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    objective: str = Field(min_length=3, max_length=4000)
    file_ids: list[uuid.UUID] = Field(default_factory=list, max_length=20)
    questions: list[str] = Field(default_factory=list, max_length=10)


class DatasetPlan(BaseModel):
    dataset: str = Field(description="Alias, e.g. D1")
    clean: CleanSpec | None = None
    aggregations: list[AggregateSpec] = Field(default_factory=list, max_length=5)
    rankings: list[RankSpec] = Field(default_factory=list, max_length=5)
    anomalies: list[AnomalySpec] = Field(default_factory=list, max_length=3)


class DataOpsPlan(BaseModel):
    datasets: list[DatasetPlan] = Field(max_length=MAX_SHEETS * 20)
    rationale: str = Field(max_length=2000)


class DataAgentOutput(AgentOutputBase):
    datasets: list[DatasetRef]
    profiles: dict[str, dict[str, Any]]  # dataset id → profile
    computations: list[Computation]
    cleaning_changes: dict[str, list[str]]  # cleaned dataset id → change descriptions
    plan_rationale: str = ""


def _fmt(value: Any) -> str:
    if isinstance(value, float):
        return f"{value:,.2f}".rstrip("0").rstrip(".")
    if isinstance(value, int):
        return f"{value:,}"
    return str(value)


def _profile_for_prompt(alias: str, ref: DatasetRef, profile: dict[str, Any]) -> dict[str, Any]:
    keep = ("name", "kind", "nulls", "distinct", "min", "max", "mean", "top_values")
    return {
        "alias": alias,
        "name": ref.name,
        "rows": profile["row_count"],
        "duplicate_rows": profile["duplicate_rows"],
        "columns": [{k: c[k] for k in keep if k in c} for c in profile["columns"]],
        "sample_rows": profile["sample_rows"][:PROMPT_SAMPLE_ROWS],
    }


class DataAgent(Agent[DataAgentInput, DataAgentOutput]):
    role: ClassVar[AgentRole] = AgentRole.DATA
    name: ClassVar[str] = "Data Agent"
    description: ClassVar[str] = (
        "Loads CSV, Excel and JSON tables; profiles, cleans, aggregates, ranks and finds "
        "outliers. Every number is computed with pandas and can be re-run."
    )
    version: ClassVar[str] = "1.0.0"
    allowed_tools: ClassVar[frozenset[str]] = frozenset(
        {
            ReadTabularTool.name,
            ProfileTool.name,
            CleanTool.name,
            AggregateTool.name,
            RankTool.name,
            AnomalyTool.name,
            QueryTool.name,
            RecomputeTool.name,
        }
    )
    input_model = DataAgentInput
    output_model = DataAgentOutput

    async def run(self, inp: DataAgentInput, ctx: AgentContext) -> DataAgentOutput:
        if not inp.file_ids:
            raise AgentInputError("The Data Agent needs at least one table file.")
        warnings: list[str] = []
        limitations: list[str] = []
        datasets: list[DatasetRef] = []
        profiles: dict[str, dict[str, Any]] = {}

        for file_id in inp.file_ids:
            ctx.cancel.check()
            try:
                first = await ctx.tools.invoke(ReadTabularTool, ReadTabularInput(file_id=file_id))
            except ToolError as exc:
                if exc.code not in ("not_tabular", "empty", "invalid_data"):
                    raise
                warnings.append(f"Skipped file {file_id}: {exc.message}")
                continue
            loaded = [first]
            for sheet in first.sheets[1:MAX_SHEETS]:
                loaded.append(
                    await ctx.tools.invoke(
                        ReadTabularTool, ReadTabularInput(file_id=file_id, sheet=sheet)
                    )
                )
            if len(first.sheets) > MAX_SHEETS:
                limitations.append(
                    f"{first.dataset.name}: only the first {MAX_SHEETS} of "
                    f"{len(first.sheets)} sheets were analysed."
                )
            for item in loaded:
                if item.dataset.truncated:
                    limitations.append(
                        f"{item.dataset.name}: only the first {item.dataset.row_count:,} rows "
                        "were loaded."
                    )
                datasets.append(item.dataset)
                profiles[str(item.dataset.id)] = item.profile
            await ctx.log("Loaded tables", file_id=str(file_id), datasets=len(loaded))

        if not datasets:
            raise AgentInputError("None of the files could be loaded as a table.")
        aliases = {f"D{i + 1}": ref for i, ref in enumerate(datasets)}
        prompt_profiles = json.dumps(
            [_profile_for_prompt(a, r, profiles[str(r.id)]) for a, r in aliases.items()],
            default=str,
        )
        ctx.cancel.check()
        plan = (
            await ctx.llm.structured(
                self.role,
                [
                    Message("system", prompts.SYSTEM),
                    Message(
                        "user", prompts.user_prompt(inp.objective, inp.questions, prompt_profiles)
                    ),
                ],
                DataOpsPlan,
            )
        ).value

        computations: list[Computation] = []
        cleaning: dict[str, list[str]] = {}
        claims: list[Claim] = [self._profile_claim(ref, profiles[str(ref.id)]) for ref in datasets]
        for step in plan.datasets:
            ref = aliases.get(step.dataset)
            if ref is None:
                warnings.append(f"Skipped operations for unknown dataset alias {step.dataset!r}.")
                continue
            target = ref
            if step.clean is not None:
                ctx.cancel.check()
                try:
                    cleaned = await ctx.tools.invoke(
                        CleanTool, CleanInput(dataset_id=ref.id, spec=step.clean)
                    )
                except ToolError as exc:
                    warnings.append(f"Cleaning {ref.name} skipped: {exc.message}")
                else:
                    target = cleaned.dataset
                    datasets.append(cleaned.dataset)
                    profiles[str(cleaned.dataset.id)] = cleaned.profile
                    cleaning[str(cleaned.dataset.id)] = cleaned.changes
            for spec in step.aggregations:
                comp = await self._try(
                    ctx,
                    warnings,
                    AggregateTool,
                    AggregateInput(
                        dataset_id=target.id, spec=spec, description=_describe_agg(spec)
                    ),
                )
                if comp:
                    computations.append(comp)
                    claims.append(_aggregate_claim(target, spec, comp))
            for rank_spec in step.rankings:
                comp = await self._try(
                    ctx,
                    warnings,
                    RankTool,
                    RankInput(
                        dataset_id=target.id, spec=rank_spec, description=_describe_rank(rank_spec)
                    ),
                )
                if comp:
                    computations.append(comp)
                    claims.append(_rank_claim(target, rank_spec, comp))
            for anomaly_spec in step.anomalies:
                comp = await self._try(
                    ctx,
                    warnings,
                    AnomalyTool,
                    AnomalyInput(
                        dataset_id=target.id,
                        spec=anomaly_spec,
                        description=f"Outliers in {anomaly_spec.column} ({anomaly_spec.method})",
                    ),
                )
                if comp:
                    computations.append(comp)
                    claims.append(_anomaly_claim(target, comp))

        total_rows = sum(r.row_count for r in aliases.values())
        summary = (
            f"Analysed {len(aliases)} table(s) with {total_rows:,} rows in total; "
            f"ran {len(computations)} computation(s)"
            + (f" and cleaned {len(cleaning)} dataset(s)." if cleaning else ".")
        )
        return DataAgentOutput(
            summary=summary,
            claims=claims,
            warnings=warnings,
            limitations=limitations,
            datasets=datasets,
            profiles=profiles,
            computations=computations,
            cleaning_changes=cleaning,
            plan_rationale=plan.rationale,
        )

    async def _try(
        self, ctx: AgentContext, warnings: list[str], tool: Any, inp: BaseModel
    ) -> Computation | None:
        """Run one computation; a bad column choice becomes a warning, not a failed node."""
        ctx.cancel.check()
        try:
            out = await ctx.tools.invoke(tool, inp)
        except ToolError as exc:
            if exc.retryable:
                raise
            warnings.append(f"{tool.name} skipped: {exc.message}")
            return None
        comp: Computation = out.computation
        return comp

    @staticmethod
    def _profile_claim(ref: DatasetRef, profile: dict[str, Any]) -> Claim:
        missing = [f"{c['name']} ({c['nulls']})" for c in profile["columns"] if c["nulls"]]
        text = (
            f"{ref.name} has {profile['row_count']:,} rows and {profile['column_count']} columns"
            f"; {profile['duplicate_rows']:,} duplicate rows"
            + (
                f"; missing values in {', '.join(missing[:10])}"
                if missing
                else "; no missing values"
            )
            + "."
        )
        return Claim(
            text=text,
            evidence=[Evidence(kind="agent_output", ref=f"dataset:{ref.id}", excerpt="profile")],
            confidence="verified",
        )


def _describe_agg(spec: AggregateSpec) -> str:
    metrics = ", ".join(f"{m.fn} of {m.column}" for m in spec.metrics)
    return metrics + (f" by {', '.join(spec.group_by)}" if spec.group_by else "")


def _describe_rank(spec: RankSpec) -> str:
    order = "Bottom" if spec.ascending else "Top"
    what = f"{spec.group_by} by {spec.fn} of {spec.column}" if spec.group_by else spec.column
    return f"{order} {spec.top_n}: {what}"


def _evidence(comp: Computation) -> list[Evidence]:
    return [Evidence(kind="computation", ref=str(comp.id), excerpt=comp.description or comp.op)]


def _aggregate_claim(ref: DatasetRef, spec: AggregateSpec, comp: Computation) -> Claim:
    rows = comp.result["rows"]
    if not rows:
        text = f"{_describe_agg(spec)} in {ref.name}: no rows matched."
    elif not spec.group_by:
        values = ", ".join(f"{k} = {_fmt(v)}" for k, v in rows[0].items())
        text = f"In {ref.name}: {values}."
    else:
        first = rows[0]
        group = ", ".join(_fmt(first[g]) for g in spec.group_by)
        metric = spec.metrics[0].output_name if spec.sort_by is None else spec.sort_by
        text = (
            f"{_describe_agg(spec)} in {ref.name} ({len(rows)} groups shown): "
            f"first is {group} with {metric} = {_fmt(first.get(metric))}."
        )
    return Claim(text=text, evidence=_evidence(comp), confidence="verified")


def _rank_claim(ref: DatasetRef, spec: RankSpec, comp: Computation) -> Claim:
    rows = comp.result["rows"]
    if not rows:
        return Claim(
            text=f"{_describe_rank(spec)} in {ref.name}: no rows.",
            evidence=_evidence(comp),
            confidence="verified",
        )
    if spec.group_by:
        key = f"{spec.fn}_{spec.column}"
        listed = "; ".join(f"{_fmt(r[spec.group_by])} ({_fmt(r[key])})" for r in rows[:5])
    else:
        listed = "; ".join(f"row {r['row']} ({_fmt(r[spec.column])})" for r in rows[:5])
    return Claim(
        text=f"{_describe_rank(spec)} in {ref.name}: {listed}.",
        evidence=_evidence(comp),
        confidence="verified",
    )


def _anomaly_claim(ref: DatasetRef, comp: Computation) -> Claim:
    r = comp.result
    bounds = r["bounds"]
    text = (
        f"{r['count']} of {r['checked']} values in {r['column']} ({ref.name}) are outliers by "
        f"{r['method'].upper()} (outside {_fmt(bounds['lower'])} to {_fmt(bounds['upper'])})."
    )
    return Claim(text=text, evidence=_evidence(comp), confidence="verified")
