"""Manager Agent: proposes the workflow plan. Code validates it and adds the mandatory tail.

The agent only proposes; ``app.orchestration.planner`` validates the proposal and, if it is
rejected, calls the agent once more with the validator's reasons.
"""

from __future__ import annotations

import uuid
from typing import ClassVar

from pydantic import BaseModel, ConfigDict, Field

from app.agents.base import Agent, AgentContext
from app.agents.contracts import AgentOutputBase
from app.agents.manager import prompts
from app.agents.manager.schema import PlanProposal
from app.core.states import AgentRole, FileType
from app.providers.types import Message


class PlanningFile(BaseModel):
    id: uuid.UUID
    name: str = Field(max_length=255)
    type: FileType


class AgentOption(BaseModel):
    role: AgentRole
    description: str
    params: list[str]


class ManagerAgentInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    goal: str = Field(min_length=3, max_length=20_000)
    instructions: str = Field(default="", max_length=20_000)
    files: list[PlanningFile] = Field(default_factory=list, max_length=50)
    agents: list[AgentOption] = Field(min_length=1)
    feedback: list[str] = Field(default_factory=list, max_length=30)


class ManagerAgentOutput(AgentOutputBase):
    proposal: PlanProposal


class ManagerAgent(Agent[ManagerAgentInput, ManagerAgentOutput]):
    role: ClassVar[AgentRole] = AgentRole.MANAGER
    name: ClassVar[str] = "Manager Agent"
    description: ClassVar[str] = (
        "Understands the goal, plans the steps and chooses the agents. The plan is checked "
        "by code, and verification and the report are always added."
    )
    version: ClassVar[str] = "1.0.0"
    allowed_tools: ClassVar[frozenset[str]] = frozenset()
    input_model = ManagerAgentInput
    output_model = ManagerAgentOutput

    async def run(self, inp: ManagerAgentInput, ctx: AgentContext) -> ManagerAgentOutput:
        files = "\n".join(
            f"[F{i}] {f.name} ({f.type.value})" for i, f in enumerate(inp.files, start=1)
        )
        agents = "\n".join(
            f"- {a.role.value}: {a.description}"
            + (f" Parameters: {', '.join(a.params)}." if a.params else "")
            for a in inp.agents
        )
        feedback = "\n".join(f"- {f}" for f in inp.feedback)
        ctx.cancel.check()
        proposal = (
            await ctx.llm.structured(
                self.role,
                [
                    Message("system", prompts.SYSTEM),
                    Message(
                        "user",
                        prompts.plan_prompt(inp.goal, inp.instructions, files, agents, feedback),
                    ),
                ],
                PlanProposal,
                max_output_tokens=6000,
            )
        ).value
        return ManagerAgentOutput(
            summary=f"Proposed {len(proposal.nodes)} step(s) for a {proposal.domain.value} goal.",
            proposal=proposal,
        )
