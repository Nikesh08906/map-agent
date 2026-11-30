"""The plan the Manager Agent proposes. Validation lives in ``app.orchestration.plan``."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.core.states import AgentRole, Domain

MAX_WORKER_NODES = 12


class Condition(BaseModel):
    """Run the step only if an ancestor step produced something of this kind."""

    model_config = ConfigDict(extra="forbid")
    node: str
    has: Literal["claims", "computations", "charts", "findings"]


class PlannedNode(BaseModel):
    model_config = ConfigDict(extra="forbid")
    key: str = Field(pattern=r"^[a-z][a-z0-9_]{0,30}$")
    role: AgentRole
    objective: str = Field(min_length=3, max_length=2000)
    depends_on: list[str] = Field(default_factory=list, max_length=10)
    files: list[int] = Field(default_factory=list, max_length=20)  # the N of [FN]
    params: dict[str, Any] = Field(default_factory=dict)
    condition: Condition | None = None


class PlanProposal(BaseModel):
    """What the Manager Agent returns."""

    domain: Domain
    rationale: str = Field(max_length=2000)
    criteria: list[str] = Field(default_factory=list, max_length=10)
    nodes: list[PlannedNode] = Field(min_length=1, max_length=MAX_WORKER_NODES)
