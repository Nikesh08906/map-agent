"""The workflow plan: what the Manager Agent proposes, and the validator that decides whether
it may run.

The model proposes worker steps only. Code validates them (unique keys, known and available
roles, existing dependencies, no cycles, conditions that refer to ancestors, role parameters
and file needs) and then appends the mandatory tail itself: a Verification step that depends
on every worker step and a Report step after it. The model can't remove or reorder the tail.
"""

from __future__ import annotations

import uuid
from collections import deque
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

from pydantic import BaseModel

from app.agents.manager.schema import MAX_WORKER_NODES, Condition, PlanProposal
from app.core.states import AgentRole, Domain, FileType

__all__ = ["MAX_WORKER_NODES", "PlanProposal"]
SYSTEM_ROLES = frozenset({AgentRole.MANAGER, AgentRole.VERIFICATION, AgentRole.REPORT})
VERIFY_KEY, REPORT_KEY = "verify", "report"

TABULAR = frozenset({FileType.CSV, FileType.XLSX, FileType.JSON})
DOCUMENTS = frozenset(
    {FileType.PDF, FileType.DOCX, FileType.TXT, FileType.MARKDOWN, FileType.IMAGE}
)
SOURCE = frozenset(
    {FileType.SOURCE_CODE, FileType.TXT, FileType.MARKDOWN, FileType.JSON, FileType.CSV}
)
FILE_TYPES: dict[AgentRole, frozenset[FileType]] = {
    AgentRole.DATA: TABULAR,
    AgentRole.DOCUMENT: DOCUMENTS,
    AgentRole.CODING: SOURCE,
}
# Parameters the planner may set per role (everything else comes from upstream steps).
ROLE_PARAMS: dict[AgentRole, frozenset[str]] = {
    AgentRole.DATA: frozenset({"questions"}),
    AgentRole.DOCUMENT: frozenset({"fields"}),
    AgentRole.CODING: frozenset({"mode", "run_tests"}),
    AgentRole.RESEARCH: frozenset({"max_queries", "max_sources"}),
    AgentRole.VISUALIZATION: frozenset({"max_charts"}),
    AgentRole.ANALYSIS: frozenset(),
}
CODING_MODES = frozenset({"generate", "modify", "review", "test", "document", "debug"})


class FileInfo(BaseModel):
    id: uuid.UUID
    name: str
    type: FileType


class NodeSpec(BaseModel):
    """A validated node, ready to persist."""

    key: str
    role: AgentRole
    objective: str
    depends_on: list[str]
    file_ids: list[uuid.UUID]
    params: dict[str, Any]
    condition: Condition | None
    is_system: bool


class ValidatedPlan(BaseModel):
    domain: Domain
    rationale: str
    criteria: list[str]
    nodes: list[NodeSpec]  # topological order, tail last


@dataclass
class PlanError(Exception):
    errors: list[str] = field(default_factory=list)

    def __str__(self) -> str:
        return "; ".join(self.errors)


def topological_order(nodes: dict[str, list[str]]) -> list[str] | None:
    """Kahn's algorithm, stable in input order. None if there is a cycle."""
    indegree = {k: 0 for k in nodes}
    children: dict[str, list[str]] = {k: [] for k in nodes}
    for key, deps in nodes.items():
        for dep in deps:
            indegree[key] += 1
            children[dep].append(key)
    queue = deque(k for k in nodes if indegree[k] == 0)
    order: list[str] = []
    while queue:
        key = queue.popleft()
        order.append(key)
        for child in children[key]:
            indegree[child] -= 1
            if indegree[child] == 0:
                queue.append(child)
    return order if len(order) == len(nodes) else None


def ancestors(key: str, deps: dict[str, list[str]]) -> set[str]:
    seen: set[str] = set()
    stack = list(deps.get(key, []))
    while stack:
        k = stack.pop()
        if k not in seen:
            seen.add(k)
            stack.extend(deps.get(k, []))
    return seen


def validate_plan(
    proposal: PlanProposal,
    *,
    files: list[FileInfo],
    available: Iterable[AgentRole],
    goal: str,
) -> ValidatedPlan:
    """Raises PlanError listing every problem (so one repair prompt can fix them all)."""
    usable = set(available)
    errors: list[str] = []
    keys = [n.key for n in proposal.nodes]
    duplicates = sorted({k for k in keys if keys.count(k) > 1})
    if duplicates:
        errors.append(f"Duplicate step keys: {', '.join(duplicates)}.")
    if set(keys) & {VERIFY_KEY, REPORT_KEY}:
        errors.append(f"The keys {VERIFY_KEY!r} and {REPORT_KEY!r} are reserved.")
    deps = {n.key: list(dict.fromkeys(n.depends_on)) for n in proposal.nodes}
    for node in proposal.nodes:
        where = f"Step {node.key!r}"
        if node.role in SYSTEM_ROLES:
            errors.append(f"{where}: {node.role.value} steps are added automatically.")
        elif node.role not in usable:
            errors.append(f"{where}: the {node.role.value} agent is not available.")
        missing = [d for d in node.depends_on if d not in deps]
        if missing:
            errors.append(f"{where} depends on unknown steps: {', '.join(missing)}.")
        if node.key in node.depends_on:
            errors.append(f"{where} depends on itself.")
        allowed = ROLE_PARAMS.get(node.role, frozenset())
        extra = sorted(set(node.params) - allowed)
        if extra:
            errors.append(f"{where}: parameters not allowed for {node.role.value}: {extra}.")
        if node.role is AgentRole.CODING and node.params.get("mode") not in CODING_MODES:
            errors.append(f"{where}: params.mode must be one of {sorted(CODING_MODES)}.")
        bad_files = [i for i in node.files if not 1 <= i <= len(files)]
        if bad_files:
            errors.append(f"{where}: unknown file numbers {bad_files}.")
        if node.role in (AgentRole.ANALYSIS, AgentRole.VISUALIZATION) and not node.depends_on:
            errors.append(f"{where}: {node.role.value} needs at least one earlier step.")
    order = None if errors else topological_order(deps)
    if order is None:
        if not errors:
            errors.append("The steps' dependencies form a cycle.")
        raise PlanError(errors)

    by_key = {n.key: n for n in proposal.nodes}
    specs: list[NodeSpec] = []
    for key in order:
        node = by_key[key]
        where = f"Step {key!r}"
        if node.condition is not None and node.condition.node not in ancestors(key, deps):
            errors.append(f"{where}: its condition must refer to a step it depends on.")
        if node.role is AgentRole.VISUALIZATION and not any(
            by_key[a].role is AgentRole.DATA for a in ancestors(key, deps)
        ):
            errors.append(f"{where}: charts need a DATA step before them.")
        file_ids: list[uuid.UUID] = []
        if node.role in FILE_TYPES:
            wanted = FILE_TYPES[node.role]
            chosen = [files[i - 1] for i in node.files] or [f for f in files if f.type in wanted]
            unfit = [f.name for f in chosen if f.type not in wanted]
            if unfit:
                errors.append(f"{where}: {node.role.value} can't read {', '.join(unfit)}.")
            file_ids = [f.id for f in chosen if f.type in wanted]
            needs_files = node.role is not AgentRole.CODING or node.params.get("mode") != "generate"
            if needs_files and not file_ids:
                errors.append(f"{where}: no attached file suits the {node.role.value} agent.")
        specs.append(
            NodeSpec(
                key=key,
                role=node.role,
                objective=node.objective,
                depends_on=deps[key],
                file_ids=file_ids,
                params=node.params,
                condition=node.condition,
                is_system=False,
            )
        )
    if errors:
        raise PlanError(errors)

    workers = [s.key for s in specs]
    criteria = [c.strip() for c in proposal.criteria if c.strip()] or [goal]
    specs.append(
        NodeSpec(
            key=VERIFY_KEY,
            role=AgentRole.VERIFICATION,
            objective="Check every result against the goal and the evidence.",
            depends_on=workers,
            file_ids=[],
            params={},
            condition=None,
            is_system=True,
        )
    )
    specs.append(
        NodeSpec(
            key=REPORT_KEY,
            role=AgentRole.REPORT,
            objective="Write the final report from the verified results.",
            depends_on=[VERIFY_KEY],
            file_ids=[],
            params={},
            condition=None,
            is_system=True,
        )
    )
    return ValidatedPlan(
        domain=proposal.domain, rationale=proposal.rationale, criteria=criteria, nodes=specs
    )
