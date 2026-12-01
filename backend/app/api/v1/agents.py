from __future__ import annotations

from dataclasses import asdict

from fastapi import APIRouter, Request

from app.api.deps import CurrentDep, SettingsDep
from app.providers.catalog import ModelCatalog
from app.schemas.agents import AgentOut, AgentsOut
from app.services.catalog import agent_catalogue

router = APIRouter(prefix="/agents", tags=["agents"])


@router.get("", response_model=AgentsOut)
async def list_agents(request: Request, current: CurrentDep, settings: SettingsDep) -> AgentsOut:
    """The agents, their tools, and whether each can run with the current configuration."""
    del current  # authentication only; the catalogue is the same for every user
    catalog: ModelCatalog = request.app.state.llm_catalog
    return AgentsOut(items=[AgentOut(**asdict(a)) for a in agent_catalogue(settings, catalog)])
