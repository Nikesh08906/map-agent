"""Persists LLM usage for a workflow or execution (the LLMClient's usage sink)."""

from __future__ import annotations

import uuid

from app.db.session import Database, set_rls_user
from app.providers.client import UsageRecord
from app.repositories.model_usage import ModelUsageRepository


class DbUsageSink:
    """Writes each call in its own short transaction, so usage is kept even when the agent's
    own work later fails or is rolled back."""

    def __init__(
        self,
        db: Database,
        *,
        owner_id: uuid.UUID,
        workflow_id: uuid.UUID | None = None,
        execution_id: uuid.UUID | None = None,
    ) -> None:
        self._db = db
        self.owner_id = owner_id
        self.workflow_id = workflow_id
        self.execution_id = execution_id

    async def __call__(self, record: UsageRecord) -> None:
        async with self._db.sessionmaker() as session:
            set_rls_user(session, self.owner_id)
            await ModelUsageRepository(session).add(
                owner_id=self.owner_id,
                workflow_id=self.workflow_id,
                execution_id=self.execution_id,
                provider=record.provider,
                model=record.model,
                prompt_tokens=record.usage.prompt_tokens,
                completion_tokens=record.usage.completion_tokens,
                cost_usd=record.cost_usd,
                latency_ms=record.latency_ms or None,
                status=record.status,
                error_kind=record.error_kind,
                request_id=record.request_id,
            )
            await session.commit()
