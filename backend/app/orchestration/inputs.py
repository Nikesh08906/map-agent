"""Hand-offs: build each step's typed input from the plan and its ancestors' outputs.

Inputs are assembled by code from stored outputs, never by a model, and every piece is
recorded as a binding (which step, which part) so the hand-off can be audited later.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from typing import Any

from pydantic import BaseModel

from app.agents.analysis.agent import AnalysisAgentInput, EvidenceItem
from app.agents.coding.agent import CodingAgentInput
from app.agents.contracts import Claim
from app.agents.data.agent import DataAgentInput
from app.agents.document.agent import DocumentAgentInput, FieldRequest
from app.agents.report.agent import ChartInfo, ReportAgentInput
from app.agents.research.agent import ResearchAgentInput
from app.agents.verification.agent import ClaimToCheck, VerificationAgentInput
from app.agents.visualization.agent import VisualizationAgentInput
from app.core.states import AgentRole, Domain, VerificationStatus

MAX_CLAIMS = 300


class NoInputError(Exception):
    """The step has nothing to work on (e.g. no upstream results)."""


@dataclass(frozen=True, slots=True)
class Upstream:
    key: str
    role: AgentRole
    node_id: uuid.UUID
    output_id: uuid.UUID
    payload: dict[str, Any]


@dataclass
class BuiltInput:
    model: BaseModel
    bindings: list[tuple[Upstream, str]] = field(default_factory=list)  # (from, what)


@dataclass(frozen=True, slots=True)
class StepSpec:
    key: str
    role: AgentRole
    objective: str
    file_ids: list[uuid.UUID]
    params: dict[str, Any]


def has(payload: dict[str, Any], kind: str) -> bool:
    value = payload.get(kind)
    return isinstance(value, list) and len(value) > 0


def _claims(u: Upstream) -> list[Claim]:
    return [Claim.model_validate(c) for c in u.payload.get("claims", [])]


def build_input(
    step: StepSpec,
    ancestors: list[Upstream],
    *,
    goal: str,
    criteria: list[str],
    domain: Domain | None = None,
) -> BuiltInput:
    p = step.params
    if step.role is AgentRole.DATA:
        return BuiltInput(
            DataAgentInput(
                objective=step.objective, file_ids=step.file_ids, questions=p.get("questions", [])
            )
        )
    if step.role is AgentRole.DOCUMENT:
        return BuiltInput(
            DocumentAgentInput(
                objective=step.objective,
                file_ids=step.file_ids,
                fields=[FieldRequest.model_validate(f) for f in p.get("fields", [])],
            )
        )
    if step.role is AgentRole.CODING:
        return BuiltInput(
            CodingAgentInput(
                objective=step.objective,
                mode=p["mode"],
                file_ids=step.file_ids,
                run_tests=bool(p.get("run_tests", True)),
            )
        )
    if step.role is AgentRole.RESEARCH:
        return BuiltInput(
            ResearchAgentInput(
                question=step.objective,
                **{k: p[k] for k in ("max_queries", "max_sources") if k in p},
            )
        )

    workers = [u for u in ancestors if u.role not in (AgentRole.VERIFICATION, AgentRole.REPORT)]
    if step.role is AgentRole.VISUALIZATION:
        ids: list[uuid.UUID] = []
        bindings: list[tuple[Upstream, str]] = []
        for u in workers:
            found = [uuid.UUID(c["id"]) for c in u.payload.get("computations", [])]
            if found:
                ids.extend(found)
                bindings.append((u, "computations"))
        if not ids:
            raise NoInputError("No computed tables to chart.")
        return BuiltInput(
            VisualizationAgentInput(
                objective=step.objective,
                computation_ids=list(dict.fromkeys(ids))[:20],
                **({"max_charts": p["max_charts"]} if "max_charts" in p else {}),
            ),
            bindings,
        )
    if step.role is AgentRole.ANALYSIS:
        evidence: list[EvidenceItem] = []
        bindings = []
        for u in workers:
            claims = _claims(u)
            if claims:
                bindings.append((u, "claims"))
            for c in claims:
                excerpt = next((e.excerpt for e in c.evidence if e.excerpt), None)
                text = c.text if not excerpt else f"{c.text} (quote: {excerpt[:300]})"
                evidence.append(
                    EvidenceItem(
                        text=text[:2000], confidence=c.confidence, source=f"{u.key} ({u.role})"
                    )
                )
        if not evidence:
            raise NoInputError("No results from earlier steps to analyse.")
        return BuiltInput(
            AnalysisAgentInput(objective=step.objective, evidence=evidence[:200]), bindings
        )
    if step.role is AgentRole.VERIFICATION:
        to_check: list[ClaimToCheck] = []
        bindings = []
        for u in workers:
            claims = _claims(u)
            if claims:
                bindings.append((u, "claims"))
            to_check.extend(ClaimToCheck(claim=c, source=u.role.value) for c in claims)
        if not to_check:
            raise NoInputError("No step produced any results to verify.")
        return BuiltInput(
            VerificationAgentInput(objective=goal, criteria=criteria, claims=to_check[:MAX_CLAIMS]),
            bindings,
        )
    if step.role is AgentRole.REPORT:
        claims_out: list[Claim] = []
        charts: list[ChartInfo] = []
        limitations: list[str] = []
        status: VerificationStatus | None = None
        bindings = []
        for u in ancestors:
            if u.role is AgentRole.VERIFICATION:
                status = VerificationStatus(u.payload["status"])
                limitations.extend(u.payload.get("limitations", []))
                bindings.append((u, "status"))
                continue
            if u.role is AgentRole.REPORT:
                continue
            claims_out.extend(_claims(u))
            limitations.extend(u.payload.get("limitations", []))
            bindings.append((u, "claims"))
            for chart in u.payload.get("charts", []):
                charts.append(ChartInfo(id=str(chart["id"]), title=chart["spec"].get("title", "")))
        if not claims_out:
            raise NoInputError("No results to report.")
        return BuiltInput(
            ReportAgentInput(
                objective=goal,
                verification_status=status,
                claims=claims_out[:MAX_CLAIMS],
                charts=charts[:20],
                limitations=list(dict.fromkeys(limitations))[:50],
                domain=domain,
            ),
            bindings,
        )
    raise NoInputError(f"{step.role.value} steps are not run by the workflow engine.")
