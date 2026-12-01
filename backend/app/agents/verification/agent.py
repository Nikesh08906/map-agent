"""Verification Agent: decides PASS or FAIL before anything is delivered.

Two layers. Deterministic checks first, for every claim: it has evidence; each cited
computation recomputes to the same digest; numbers in a computation-backed claim appear in
that computation's result; quoted evidence carries its quote; uncertain claims are flagged.
Then a model judges each acceptance criterion against the claims, citing them. PASS needs no
blocking check failure and every criterion met; otherwise FAIL with a retry recommendation.
"""

from __future__ import annotations

import json
import uuid
from typing import ClassVar, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.agents.base import Agent, AgentContext
from app.agents.contracts import AgentOutputBase, Claim, Evidence
from app.agents.quotes import unsupported_numbers
from app.agents.verification import prompts
from app.core.states import AgentRole, VerificationStatus
from app.providers.types import Message
from app.tools.base import ToolError
from app.tools.data_tools import GetComputationTool, RecomputeInput, RecomputeTool
from app.tools.workspace import result_digest

Severity = Literal["blocker", "warning"]
FIXABLE_ROLES = frozenset(
    {
        AgentRole.DATA,
        AgentRole.DOCUMENT,
        AgentRole.RESEARCH,
        AgentRole.ANALYSIS,
        AgentRole.CODING,
        AgentRole.VISUALIZATION,
    }
)


class ClaimToCheck(BaseModel):
    model_config = ConfigDict(extra="forbid")
    claim: Claim
    source: str = Field(default="", max_length=200)  # which step produced it, e.g. "DATA"


class VerificationAgentInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    objective: str = Field(min_length=3, max_length=4000)
    criteria: list[str] = Field(default_factory=list, max_length=20)
    claims: list[ClaimToCheck] = Field(min_length=1, max_length=300)


class Check(BaseModel):
    claim: str  # C1, C2, ...
    check: str
    passed: bool
    severity: Severity
    detail: str


class Verdict(BaseModel):
    criterion: int  # 1-based
    verdict: Literal["met", "partial", "not_met"]
    claims: list[int] = Field(default_factory=list, max_length=30)
    reason: str = Field(max_length=1500)
    fix_role: AgentRole | None = None
    fix: str = Field(default="", max_length=1000)


class Judgement(BaseModel):
    verdicts: list[Verdict] = Field(default_factory=list, max_length=20)


class CriterionResult(BaseModel):
    criterion: str
    verdict: Literal["met", "partial", "not_met"]
    claims: list[str]
    reason: str


class RetryRecommendation(BaseModel):
    roles: list[AgentRole]
    instructions: list[str]


class VerificationAgentOutput(AgentOutputBase):
    status: VerificationStatus
    checks: list[Check]
    criteria: list[CriterionResult]
    blocking_failures: int
    retry_recommendation: RetryRecommendation | None


class VerificationAgent(Agent[VerificationAgentInput, VerificationAgentOutput]):
    role: ClassVar[AgentRole] = AgentRole.VERIFICATION
    name: ClassVar[str] = "Verification Agent"
    description: ClassVar[str] = (
        "Checks results before delivery: recomputes numbers, checks citations and quotes, "
        "and judges each acceptance criterion. Returns PASS or FAIL with what to redo."
    )
    version: ClassVar[str] = "1.0.0"
    allowed_tools: ClassVar[frozenset[str]] = frozenset(
        {RecomputeTool.name, GetComputationTool.name}
    )
    input_model = VerificationAgentInput
    output_model = VerificationAgentOutput

    async def run(self, inp: VerificationAgentInput, ctx: AgentContext) -> VerificationAgentOutput:
        checks = await self._checks(inp, ctx)
        criteria = inp.criteria or [inp.objective]
        judgement = await self._judge(inp, ctx, criteria, checks)

        warnings: list[str] = []
        results: list[CriterionResult] = []
        retry_roles: list[AgentRole] = []
        instructions: list[str] = []
        by_criterion = {v.criterion: v for v in judgement.verdicts}
        for i, criterion in enumerate(criteria, start=1):
            v = by_criterion.get(i)
            if v is None:
                warnings.append(f"No verdict was given for criterion {i}; treated as not met.")
                results.append(
                    CriterionResult(
                        criterion=criterion, verdict="not_met", claims=[], reason="No verdict."
                    )
                )
                continue
            cited = [n for n in dict.fromkeys(v.claims) if 1 <= n <= len(inp.claims)]
            verdict = v.verdict
            if verdict != "not_met" and not cited:
                warnings.append(f"Criterion {i} was judged {verdict} without citing claims.")
                verdict = "not_met"
            results.append(
                CriterionResult(
                    criterion=criterion,
                    verdict=verdict,
                    claims=[f"C{n}" for n in cited],
                    reason=v.reason,
                )
            )
            if verdict != "met":
                if v.fix_role in FIXABLE_ROLES and v.fix_role not in retry_roles:
                    retry_roles.append(v.fix_role)
                instructions.append(f"Criterion {i} ({verdict}): {v.fix or v.reason}"[:1000])

        blockers = [c for c in checks if not c.passed and c.severity == "blocker"]
        for c in blockers:
            source = inp.claims[int(c.claim[1:]) - 1].source
            role = _role(source)
            if role in FIXABLE_ROLES and role not in retry_roles:
                retry_roles.append(role)
            instructions.append(f"{c.claim} ({source or 'unknown step'}): {c.detail}"[:1000])
        passed = not blockers and all(r.verdict == "met" for r in results)
        status = VerificationStatus.PASS if passed else VerificationStatus.FAIL
        met = sum(r.verdict == "met" for r in results)
        failed_checks = sum(not c.passed for c in checks)
        return VerificationAgentOutput(
            summary=(
                f"{status.value}: {met} of {len(results)} criteria met; "
                f"{len(blockers)} blocking and {failed_checks - len(blockers)} other check "
                "failure(s)."
            ),
            claims=[
                Claim(
                    text=f"Criterion {r.criterion!r}: {r.verdict}.",
                    evidence=[
                        Evidence(kind="agent_output", ref=ref, excerpt=None) for ref in r.claims
                    ],
                    confidence="supported",
                )
                for r in results
            ],
            warnings=warnings,
            limitations=[
                "Web quotes are checked when pages are fetched; pages are not re-fetched here.",
                "Criterion verdicts are a model's judgement over the cited claims.",
            ],
            status=status,
            checks=checks,
            criteria=results,
            blocking_failures=len(blockers),
            retry_recommendation=None
            if passed
            else RetryRecommendation(roles=retry_roles, instructions=instructions),
        )

    async def _checks(self, inp: VerificationAgentInput, ctx: AgentContext) -> list[Check]:
        saved = await ctx.checkpoints.get("verification-checks")
        if saved is not None:
            return [Check.model_validate(c) for c in saved["checks"]]
        checks: list[Check] = []
        recomputed: dict[str, tuple[bool, str]] = {}  # id -> (ok, detail)
        results: dict[str, str] = {}  # id -> result JSON (for number checks)
        for n, item in enumerate(inp.claims, start=1):
            cid, claim = f"C{n}", item.claim
            if not claim.evidence:
                checks.append(
                    Check(
                        claim=cid,
                        check="has_evidence",
                        passed=False,
                        severity="blocker",
                        detail="The claim cites no evidence.",
                    )
                )
                continue
            comp_texts: list[str] = []
            for ev in claim.evidence:
                if ev.kind == "computation":
                    if ev.ref not in recomputed:
                        recomputed[ev.ref] = await self._recompute(ctx, ev.ref, results)
                    ok, detail = recomputed[ev.ref]
                    checks.append(
                        Check(
                            claim=cid,
                            check="recompute",
                            passed=ok,
                            severity="blocker",
                            detail=detail,
                        )
                    )
                    if ev.ref in results:
                        comp_texts.append(results[ev.ref])
                elif ev.kind in ("url", "file") and not ev.excerpt:
                    checks.append(
                        Check(
                            claim=cid,
                            check="has_quote",
                            passed=False,
                            severity="warning",
                            detail=f"Evidence {ev.ref[:100]!r} has no quoted passage.",
                        )
                    )
            if comp_texts:
                missing = unsupported_numbers(claim.text, comp_texts)
                checks.append(
                    Check(
                        claim=cid,
                        check="numbers_match",
                        passed=not missing,
                        severity="blocker",
                        detail="Numbers in the claim match the computation."
                        if not missing
                        else f"Not in the computed result: {', '.join(missing)}.",
                    )
                )
            if claim.confidence == "uncertain":
                checks.append(
                    Check(
                        claim=cid,
                        check="confidence",
                        passed=False,
                        severity="warning",
                        detail="The producing step marked this claim uncertain.",
                    )
                )
        await ctx.checkpoints.put(
            "verification-checks", {"checks": [c.model_dump(mode="json") for c in checks]}
        )
        return checks

    async def _recompute(
        self, ctx: AgentContext, ref: str, results: dict[str, str]
    ) -> tuple[bool, str]:
        try:
            comp_id = uuid.UUID(ref)
        except ValueError:
            return False, f"Evidence ref {ref[:60]!r} is not a computation id."
        ctx.cancel.check()
        try:
            comp = (
                await ctx.tools.invoke(GetComputationTool, RecomputeInput(computation_id=comp_id))
            ).computation
            check = await ctx.tools.invoke(RecomputeTool, RecomputeInput(computation_id=comp_id))
        except ToolError as exc:
            return False, f"Computation {ref} could not be checked: {exc.message}"
        if result_digest(comp.result) != comp.result_sha256:
            return False, f"Computation {ref}'s stored result was changed after it was recorded."
        if not check.matches:
            return False, f"Computation {ref} gives a different result when re-run."
        # Only a confirmed result is used for the number check (a failed one is already a
        # blocker). The typed spec counts too (e.g. top_n=2), and so do the table's row and
        # column counts ("4 groups shown"); the free-text description does not.
        shape = [
            len(comp.result[k]) for k in ("rows", "columns") if isinstance(comp.result.get(k), list)
        ]
        results[ref] = json.dumps([comp.result, comp.spec, shape], default=str)
        return True, f"Computation {ref} re-ran to the same result."

    async def _judge(
        self,
        inp: VerificationAgentInput,
        ctx: AgentContext,
        criteria: list[str],
        checks: list[Check],
    ) -> Judgement:
        saved = await ctx.checkpoints.get("verification-judgement")
        if saved is not None:
            return Judgement.model_validate(saved)
        claims = json.dumps(
            [
                {
                    "n": f"C{i}",
                    "text": c.claim.text,
                    "confidence": c.claim.confidence,
                    "source": c.source,
                    "evidence": [
                        {"kind": e.kind, "excerpt": (e.excerpt or "")[:300]}
                        for e in c.claim.evidence
                    ],
                }
                for i, c in enumerate(inp.claims, start=1)
            ],
            ensure_ascii=False,
        )
        issues = "\n".join(f"- {c.claim}: {c.detail}" for c in checks if not c.passed) or "None."
        numbered = "\n".join(f"{i}. {c}" for i, c in enumerate(criteria, start=1))
        ctx.cancel.check()
        judgement = (
            await ctx.llm.structured(
                self.role,
                [
                    Message("system", prompts.SYSTEM),
                    Message("user", prompts.judge_prompt(inp.objective, numbered, claims, issues)),
                ],
                Judgement,
            )
        ).value
        await ctx.checkpoints.put("verification-judgement", judgement.model_dump(mode="json"))
        return judgement


def _role(source: str) -> AgentRole | None:
    try:
        return AgentRole(source.strip().upper())
    except ValueError:
        return None
