"""Analysis Agent: insights and recommendations that must cite the evidence they rest on.

Code checks every statement: it must cite at least one known evidence item, and every number
in it must appear in the cited evidence. Statements that fail are dropped (no citation) or
marked ``uncertain`` with a warning (unsupported number). An inference is at most
``supported``; only the Verification Agent marks things verified.
"""

from __future__ import annotations

import json
import re
from typing import ClassVar, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.agents.analysis import prompts
from app.agents.base import Agent, AgentContext
from app.agents.contracts import AgentOutputBase, Claim, Evidence
from app.core.states import AgentRole
from app.providers.types import Message

_NUMBER = re.compile(r"(?<![\w.])[-+]?\d[\d,]*(?:\.\d+)?%?")


class EvidenceItem(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: str = Field(min_length=1, max_length=2000)
    confidence: Literal["verified", "supported", "uncertain"]
    source: str = Field(default="", max_length=500)  # e.g. "DATA node" or a URL


class AnalysisAgentInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    objective: str = Field(min_length=3, max_length=4000)
    evidence: list[EvidenceItem] = Field(min_length=1, max_length=200)


class Statement(BaseModel):
    text: str = Field(max_length=1500)
    evidence: list[int] = Field(default_factory=list, max_length=20)  # the N of [EN]


class Recommendation(Statement):
    priority: Literal["high", "medium", "low"] = "medium"
    rationale: str = Field(default="", max_length=1500)


class AnalysisDraft(BaseModel):
    insights: list[Statement] = Field(default_factory=list, max_length=20)
    recommendations: list[Recommendation] = Field(default_factory=list, max_length=15)
    open_questions: list[str] = Field(default_factory=list, max_length=10)


class RecommendationOut(BaseModel):
    claim: Claim
    priority: Literal["high", "medium", "low"]
    rationale: str


class AnalysisAgentOutput(AgentOutputBase):
    insights: list[Claim]
    recommendations: list[RecommendationOut]
    open_questions: list[str]


def numbers_in(text: str) -> set[str]:
    return {m.replace(",", "").rstrip("%").lstrip("+") for m in _NUMBER.findall(text)}


class AnalysisAgent(Agent[AnalysisAgentInput, AnalysisAgentOutput]):
    role: ClassVar[AgentRole] = AgentRole.ANALYSIS
    name: ClassVar[str] = "Analysis Agent"
    description: ClassVar[str] = (
        "Interprets checked results and makes recommendations. Every statement cites its "
        "evidence, and numbers not found in that evidence are flagged."
    )
    version: ClassVar[str] = "1.0.0"
    allowed_tools: ClassVar[frozenset[str]] = frozenset()
    input_model = AnalysisAgentInput
    output_model = AnalysisAgentOutput

    async def run(self, inp: AnalysisAgentInput, ctx: AgentContext) -> AnalysisAgentOutput:
        draft = await self._draft(inp, ctx)
        warnings: list[str] = []

        def to_claim(statement: Statement) -> Claim | None:
            cited = [n for n in dict.fromkeys(statement.evidence) if 1 <= n <= len(inp.evidence)]
            if not cited:
                warnings.append(f"Dropped an uncited statement: {statement.text[:120]!r}")
                return None
            items = [inp.evidence[n - 1] for n in cited]
            known = set().union(*(numbers_in(i.text) for i in items))
            unsupported = sorted(numbers_in(statement.text) - known)
            if unsupported:
                warnings.append(
                    f"Numbers not in the cited evidence ({', '.join(unsupported)}): "
                    f"{statement.text[:120]!r}"
                )
            uncertain = unsupported or any(i.confidence == "uncertain" for i in items)
            return Claim(
                text=statement.text,
                evidence=[
                    Evidence(kind="agent_output", ref=f"E{n}", excerpt=inp.evidence[n - 1].text)
                    for n in cited
                ],
                confidence="uncertain" if uncertain else "supported",
            )

        insights = [c for s in draft.insights if (c := to_claim(s)) is not None]
        recommendations = [
            RecommendationOut(claim=c, priority=r.priority, rationale=r.rationale)
            for r in draft.recommendations
            if (c := to_claim(r)) is not None
        ]
        return AnalysisAgentOutput(
            summary=f"{len(insights)} insight(s) and {len(recommendations)} recommendation(s).",
            claims=[*insights, *(r.claim for r in recommendations)],
            warnings=warnings,
            limitations=["Based only on the evidence provided to this step."],
            insights=insights,
            recommendations=recommendations,
            open_questions=draft.open_questions,
        )

    async def _draft(self, inp: AnalysisAgentInput, ctx: AgentContext) -> AnalysisDraft:
        saved = await ctx.checkpoints.get("analysis-draft")
        if saved is not None:
            return AnalysisDraft.model_validate(saved)
        listing = json.dumps(
            [
                {"n": f"E{i + 1}", "text": e.text, "confidence": e.confidence, "source": e.source}
                for i, e in enumerate(inp.evidence)
            ],
            ensure_ascii=False,
        )
        ctx.cancel.check()
        draft = (
            await ctx.llm.structured(
                self.role,
                [
                    Message("system", prompts.SYSTEM),
                    Message("user", prompts.analysis_prompt(inp.objective, listing)),
                ],
                AnalysisDraft,
            )
        ).value
        await ctx.checkpoints.put("analysis-draft", draft.model_dump(mode="json"))
        return draft
