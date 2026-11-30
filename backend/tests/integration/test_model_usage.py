"""LLM usage is persisted per call and rolled up onto the workflow."""

from __future__ import annotations

import uuid
from decimal import Decimal

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.config import Settings
from app.core.states import ProviderName
from app.db.session import Database
from app.orchestration.usage import DbUsageSink
from app.providers.budget import Budget
from app.providers.catalog import ModelCatalog
from app.providers.client import LLMClient, RetryPolicy
from app.providers.mock import MockProvider
from app.providers.types import ErrorKind, Message, ProviderError
from app.repositories.model_usage import ModelUsageRepository
from tests.conftest import SignUp


async def _no_sleep(_: float) -> None:
    return None


async def test_usage_rows_and_workflow_totals(
    sign_up: SignUp, settings: Settings, db: AsyncEngine
) -> None:
    account = await sign_up()
    other = await sign_up("bob@example.com", name="Bob")
    task = (
        await account.client.post(
            "/api/v1/tasks", headers=account.auth, json={"goal": "Summarise the quarterly report."}
        )
    ).json()
    owner = uuid.UUID(account.user_id)
    workflow_id = uuid.UUID(task["current_workflow"]["id"])

    database = Database(settings)
    try:
        mock = MockProvider.scripted(
            [ProviderError(kind=ErrorKind.SERVER, message="boom"), "x" * 400]
        )
        client = LLMClient(
            {ProviderName.MOCK: mock},
            ModelCatalog(
                {"default": ["MOCK:m"]},
                {"MOCK:m": {"input_cost_per_mtok": 1.0, "output_cost_per_mtok": 2.0}},
            ),
            retry=RetryPolicy(max_attempts=2),
            sleep=_no_sleep,
        ).bind(
            budget=Budget(),
            usage_sink=DbUsageSink(database, owner_id=owner, workflow_id=workflow_id),
        )
        resp = await client.complete("analysis", [Message("user", "y" * 4000)])
        assert resp.usage.total_tokens == 1100

        async with database.system_session() as session:
            totals = await ModelUsageRepository(session).totals(owner, workflow_id=workflow_id)
            assert totals.calls == 2
            assert (totals.prompt_tokens, totals.completion_tokens) == (1000, 100)
            assert totals.cost_usd == Decimal("0.0012")
            other_totals = await ModelUsageRepository(session).totals(uuid.UUID(other.user_id))
            assert other_totals.calls == 0
    finally:
        await database.dispose()

    async with db.begin() as conn:
        await conn.execute(text("SELECT set_config('app.bypass_rls', 'on', true)"))
        rows = (
            await conn.execute(
                text("SELECT status, error_kind FROM model_usage ORDER BY created_at, status")
            )
        ).all()
        workflow = (
            await conn.execute(
                text("SELECT usage_tokens, usage_cost_usd FROM workflows WHERE id = :id"),
                {"id": workflow_id},
            )
        ).one()
    assert sorted(rows) == [("error", "server"), ("ok", None)]
    assert workflow == (1100, Decimal("0.001200"))
