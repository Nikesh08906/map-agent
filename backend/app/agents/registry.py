"""The agent catalogue: implemented agents plus the ones still being built (shown honestly)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from app.agents.base import Agent
from app.agents.data.agent import DataAgent
from app.agents.document.agent import DocumentAgent
from app.core.states import AgentRole

IMPLEMENTED: tuple[type[Agent[Any, Any]], ...] = (DataAgent, DocumentAgent)


@dataclass(frozen=True, slots=True)
class PlannedAgent:
    role: AgentRole
    name: str
    description: str
    phase: str


PLANNED: tuple[PlannedAgent, ...] = (
    PlannedAgent(
        AgentRole.MANAGER,
        "Manager Agent",
        "Understands the goal, plans the workflow and chooses agents.",
        "Phase 7",
    ),
    PlannedAgent(
        AgentRole.RESEARCH,
        "Research Agent",
        "Searches the web and cites sources. Needs a search API key.",
        "Phase 6c",
    ),
    PlannedAgent(
        AgentRole.ANALYSIS,
        "Analysis Agent",
        "Interprets results and makes evidence-backed recommendations.",
        "Phase 6c",
    ),
    PlannedAgent(
        AgentRole.CODING,
        "Coding Agent",
        "Writes, reviews and tests code in an isolated sandbox.",
        "Phase 6b",
    ),
    PlannedAgent(
        AgentRole.VISUALIZATION,
        "Visualization Agent",
        "Builds charts from computed data.",
        "Phase 6c",
    ),
    PlannedAgent(
        AgentRole.VERIFICATION,
        "Verification Agent",
        "Checks results against the goal and the evidence before delivery.",
        "Phase 6c",
    ),
    PlannedAgent(
        AgentRole.REPORT,
        "Report Agent",
        "Writes the final report from verified results.",
        "Phase 6c",
    ),
)


def build_agents() -> dict[AgentRole, Agent[Any, Any]]:
    return {cls.role: cls() for cls in IMPLEMENTED}
