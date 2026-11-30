from __future__ import annotations

from pydantic import BaseModel

from app.core.states import AgentRole


class AgentOut(BaseModel):
    role: AgentRole
    name: str
    description: str
    version: str | None
    tools: list[str]
    implemented: bool
    available: bool
    unavailable_reason: str | None
    models: list[str]


class AgentsOut(BaseModel):
    items: list[AgentOut]
