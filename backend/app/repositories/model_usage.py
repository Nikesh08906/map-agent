"""Model usage records and per-workflow usage totals."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from decimal import Decimal

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.states import ProviderName
from app.models import ModelUsage, Workflow


@dataclass(frozen=True, slots=True)
class UsageTotals:
    calls: int
    prompt_tokens: int
    completion_tokens: int
    cost_usd: Decimal
    calls_without_price: int


class ModelUsageRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def add(
        self,
        *,
        owner_id: uuid.UUID,
        provider: ProviderName,
        model: str,
        prompt_tokens: int,
        completion_tokens: int,
        cost_usd: Decimal | None,
        latency_ms: int | None,
        status: str,
        error_kind: str | None = None,
        request_id: str | None = None,
        workflow_id: uuid.UUID | None = None,
        execution_id: uuid.UUID | None = None,
    ) -> None:
        self.session.add(
            ModelUsage(
                owner_id=owner_id,
                workflow_id=workflow_id,
                execution_id=execution_id,
                provider=provider,
                model=model[:128],
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
                cost_usd=cost_usd,
                latency_ms=latency_ms,
                status=status,
                error_kind=error_kind,
                request_id=(request_id or None) and request_id[:128],
            )
        )
        tokens = prompt_tokens + completion_tokens
        if workflow_id is not None and (tokens or cost_usd):
            # Single UPDATE, so concurrent nodes of one workflow can't lose increments.
            await self.session.execute(
                update(Workflow)
                .where(Workflow.id == workflow_id, Workflow.owner_id == owner_id)
                .values(
                    usage_tokens=Workflow.usage_tokens + tokens,
                    usage_cost_usd=Workflow.usage_cost_usd + (cost_usd or Decimal(0)),
                )
            )
        await self.session.flush()

    async def totals(
        self, owner_id: uuid.UUID, *, workflow_id: uuid.UUID | None = None
    ) -> UsageTotals:
        query = select(
            func.count(),
            func.coalesce(func.sum(ModelUsage.prompt_tokens), 0),
            func.coalesce(func.sum(ModelUsage.completion_tokens), 0),
            func.coalesce(func.sum(ModelUsage.cost_usd), 0),
            func.count().filter(ModelUsage.cost_usd.is_(None), ModelUsage.status == "ok"),
        ).where(ModelUsage.owner_id == owner_id)
        if workflow_id is not None:
            query = query.where(ModelUsage.workflow_id == workflow_id)
        calls, prompt, completion, cost, unpriced = (await self.session.execute(query)).one()
        return UsageTotals(
            int(calls), int(prompt), int(completion), Decimal(str(cost)), int(unpriced)
        )
