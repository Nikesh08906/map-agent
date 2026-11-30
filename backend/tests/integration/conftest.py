"""Fixtures for integration tests that run the workflow engine."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from typing import Any

import pytest

from app.agents.base import Agent
from app.agents.registry import IMPLEMENTED
from app.core.config import Settings
from app.core.states import AgentRole, ProviderName
from app.db.session import Database
from app.orchestration.engine import Engine, EngineConfig
from app.providers.catalog import ModelCatalog
from app.providers.client import LLMClient
from app.providers.mock import MockProvider
from app.storage.factory import build_object_store
from app.tools.base import Tool
from app.tools.registry import build_tools
from tests.conftest import SignUp, upload
from tests.fixtures.samples import SALES_CSV
from tests.integration.engine_support import Env, MakeEnv, Script


@pytest.fixture
async def engine_env(
    sign_up: SignUp, settings: Settings, processor: Any, tmp_path: Any
) -> AsyncIterator[MakeEnv]:
    databases: list[Database] = []

    async def _make(
        script: Script,
        *,
        approval: bool = False,
        agents: dict[AgentRole, Agent[Any, Any]] | None = None,
        config: EngineConfig | None = None,
        tools: dict[str, Tool[Any, Any]] | None = None,
        formats: list[str] | None = None,
    ) -> Env:
        account = await sign_up(email=f"u{uuid.uuid4().hex[:8]}@example.com")
        r = await upload(account, "sales.csv", SALES_CSV)
        assert r.status_code == 201, r.text
        file_id = r.json()["id"]
        while await processor.process_next():
            pass
        r = await account.client.post(
            "/api/v1/tasks",
            headers=account.auth,
            json={
                "goal": "Which regions sell best?",
                "file_ids": [file_id],
                "settings": {
                    "require_plan_approval": approval,
                    "export_formats": formats or ["pdf"],
                },
            },
        )
        assert r.status_code == 201, r.text
        body = r.json()
        db = Database(settings)
        databases.append(db)
        llm = LLMClient(
            {ProviderName.MOCK: MockProvider(handler=script)},
            ModelCatalog({"default": ["MOCK:m"]}),
        )
        all_agents = {cls.role: cls() for cls in IMPLEMENTED}
        all_agents.update(agents or {})
        engine = Engine(
            db=db,
            store=build_object_store(settings),
            settings=settings,
            llm=llm,
            config=config or EngineConfig(retry_backoff_s=0, poll_interval_s=0.01),
            worker_id="worker-a",
            scratch_root=tmp_path,
            agents=all_agents,
            tools={**build_tools(), **(tools or {})},
        )
        return Env(
            account,
            db,
            settings,
            uuid.UUID(body["id"]),
            uuid.UUID(body["current_workflow"]["id"]),
            script,
            engine,
        )

    yield _make
    for db in databases:
        await db.dispose()
