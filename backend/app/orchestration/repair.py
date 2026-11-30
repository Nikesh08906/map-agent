"""Repair after a failed verification: which steps to run again, as new nodes.

Finished nodes are never reopened (terminal states have no exits). A repair round instead adds
copies of the flagged worker steps and of everything downstream of them (including a new
verify and report), wired to the original nodes that are still valid. Superseded nodes and
their outputs stay in the workflow for the audit trail.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from app.core.states import AgentRole
from app.orchestration.plan import SYSTEM_ROLES, ancestors

MAX_INSTRUCTIONS = 10
MAX_INSTRUCTION_CHARS = 500


@dataclass(frozen=True, slots=True)
class GraphNode:
    key: str
    role: AgentRole
    depends_on: list[str]
    condition_node: str | None = None


@dataclass
class RepairPlan:
    round_no: int
    targets: list[str]  # original keys of the worker steps to redo
    clones: dict[str, str] = field(default_factory=dict)  # old key -> new key, in plan order
    depends_on: dict[str, list[str]] = field(default_factory=dict)  # new key -> deps
    instructions: list[str] = field(default_factory=list)


def clean_instructions(raw: list[str]) -> list[str]:
    out = [" ".join(str(i).split())[:MAX_INSTRUCTION_CHARS] for i in raw]
    return [i for i in dict.fromkeys(out) if i][:MAX_INSTRUCTIONS]


def plan_repair(
    nodes: list[GraphNode],
    *,
    current: set[str],
    roles: list[AgentRole],
    instructions: list[str],
    round_no: int,
) -> RepairPlan | None:
    """``nodes`` is the whole graph in creation order; ``current`` the keys that are live (not
    superseded). Returns None when nothing live matches the recommended roles."""
    wanted = set(roles) - SYSTEM_ROLES
    live = [n for n in nodes if n.key in current]
    targets = [n.key for n in live if n.role in wanted]
    if not targets:
        return None
    deps = {n.key: n.depends_on for n in live}
    redo = {n.key for n in live if n.key in targets or ancestors(n.key, deps) & set(targets)}
    plan = RepairPlan(round_no, targets, instructions=clean_instructions(instructions))
    for n in live:
        if n.key in redo:
            plan.clones[n.key] = repair_key(n.key, round_no)
    for old, new in plan.clones.items():
        plan.depends_on[new] = [plan.clones.get(d, d) for d in deps[old]]
    return plan


def repair_key(key: str, round_no: int) -> str:
    base = key.rsplit("_r", 1)[0] if _is_repair_key(key) else key
    return f"{base}_r{round_no}"


def _is_repair_key(key: str) -> bool:
    head, sep, tail = key.rpartition("_r")
    return bool(sep and head and tail.isdigit())
