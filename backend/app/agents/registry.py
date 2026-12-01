"""The agent catalogue: implemented agents plus the ones still being built (shown honestly)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from app.agents.analysis.agent import AnalysisAgent
from app.agents.base import Agent
from app.agents.coding.agent import CodingAgent
from app.agents.data.agent import DataAgent
from app.agents.document.agent import DocumentAgent
from app.agents.manager.agent import ManagerAgent
from app.agents.report.agent import ReportAgent
from app.agents.research.agent import ResearchAgent
from app.agents.verification.agent import VerificationAgent
from app.agents.visualization.agent import VisualizationAgent
from app.core.states import AgentRole

IMPLEMENTED: tuple[type[Agent[Any, Any]], ...] = (
    ManagerAgent,
    DataAgent,
    DocumentAgent,
    CodingAgent,
    ResearchAgent,
    AnalysisAgent,
    VisualizationAgent,
    VerificationAgent,
    ReportAgent,
)


@dataclass(frozen=True, slots=True)
class PlannedAgent:
    role: AgentRole
    name: str
    description: str
    phase: str


PLANNED: tuple[PlannedAgent, ...] = ()


def build_agents() -> dict[AgentRole, Agent[Any, Any]]:
    return {cls.role: cls() for cls in IMPLEMENTED}
