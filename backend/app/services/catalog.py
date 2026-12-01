"""The agent catalogue shown to users: what each agent does and whether it can run now."""

from __future__ import annotations

from dataclasses import dataclass

from app.agents.registry import IMPLEMENTED, PLANNED
from app.core.config import Settings
from app.core.states import AgentRole
from app.providers.catalog import ModelCatalog
from app.providers.factory import configured_providers


@dataclass(frozen=True, slots=True)
class AgentInfo:
    role: AgentRole
    name: str
    description: str
    version: str | None
    tools: list[str]
    implemented: bool
    available: bool
    unavailable_reason: str | None
    models: list[str]


def agent_catalogue(settings: Settings, catalog: ModelCatalog) -> list[AgentInfo]:
    providers = configured_providers(settings)
    out: list[AgentInfo] = []
    for cls in IMPLEMENTED:
        route = catalog.route(cls.role)
        usable = [s.key for s in route if s.provider in providers]
        out.append(
            AgentInfo(
                role=cls.role,
                name=cls.name,
                description=cls.description,
                version=cls.version,
                tools=sorted(cls.allowed_tools),
                implemented=True,
                available=bool(usable),
                unavailable_reason=None if usable else "No AI provider is configured for it.",
                models=usable,
            )
        )
    for planned in PLANNED:
        out.append(
            AgentInfo(
                role=planned.role,
                name=planned.name,
                description=planned.description,
                version=None,
                tools=[],
                implemented=False,
                available=False,
                unavailable_reason=f"Not built yet ({planned.phase}).",
                models=[],
            )
        )
    order = list(AgentRole)
    return sorted(out, key=lambda a: order.index(a.role))
