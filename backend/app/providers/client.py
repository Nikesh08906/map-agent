"""LLMClient: routing, retries, fallback, budgets, usage recording and structured output.

Agents only ever talk to this class. One call walks the role's route in order. Each model gets
up to ``max_attempts`` tries for retryable errors (rate limit, timeout, 5xx) with exponential
backoff and jitter, honouring ``Retry-After``. Auth failures, unknown models, unconfigured
providers and exhausted retries move on to the next model. Bad requests and content-filter
blocks stop immediately, because another model won't fix the request.
"""

from __future__ import annotations

import asyncio
import json
import random
import re
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from decimal import Decimal
from typing import Any, Protocol

from pydantic import BaseModel, ValidationError

from app.core.states import AgentRole, ProviderName
from app.providers.base import LLMProvider
from app.providers.budget import Budget
from app.providers.catalog import ModelCatalog, ModelSpec
from app.providers.mock import estimate_tokens
from app.providers.types import (
    TERMINAL,
    ChatRequest,
    ChatResponse,
    ErrorKind,
    Message,
    ProviderError,
    Usage,
)

MAX_REPAIR_ECHO = 4000


@dataclass(frozen=True, slots=True)
class UsageRecord:
    role: str
    provider: ProviderName
    model: str
    usage: Usage
    cost_usd: Decimal | None
    latency_ms: int
    status: str  # "ok" | "error"
    error_kind: str | None = None
    request_id: str | None = None


class UsageSink(Protocol):
    def __call__(self, record: UsageRecord) -> Awaitable[None]: ...


@dataclass(frozen=True, slots=True)
class RetryPolicy:
    max_attempts: int = 3
    backoff_base: float = 0.5
    backoff_max: float = 20.0
    max_retry_after: float = 30.0

    def delay(self, attempt: int, retry_after: float | None, rand: float) -> float | None:
        """Seconds before the next try on the same model, or None to fall back instead."""
        if retry_after is not None:
            return None if retry_after > self.max_retry_after else retry_after
        exp = min(self.backoff_max, self.backoff_base * float(2**attempt))
        return exp * (0.5 + rand / 2)  # "equal jitter": between half and the full delay


@dataclass(frozen=True, slots=True)
class StructuredResult[T: BaseModel]:
    value: T
    response: ChatResponse
    usage: Usage
    repaired: bool


@dataclass
class _Attempts:
    failures: list[str] = field(default_factory=list)
    last: ProviderError | None = None


_FENCE = re.compile(r"^\s*```(?:json)?\s*(.*?)\s*```\s*$", re.DOTALL)


def extract_json(text: str) -> Any:
    """Parse a JSON value from model output, tolerating code fences and surrounding prose."""
    stripped = text.strip()
    fenced = _FENCE.match(stripped)
    if fenced:
        stripped = fenced.group(1)
    try:
        return json.loads(stripped)
    except json.JSONDecodeError:
        pass
    start, end = stripped.find("{"), stripped.rfind("}")
    if start == -1 or end <= start:
        raise ValueError("no JSON object found in the output")
    return json.loads(stripped[start : end + 1])


def schema_instruction(schema: dict[str, Any]) -> str:
    return (
        "Respond with a single JSON object and nothing else: no prose, no code fences. "
        "It must validate against this JSON Schema:\n" + json.dumps(schema, separators=(",", ":"))
    )


class LLMClient:
    def __init__(
        self,
        providers: Mapping[ProviderName, LLMProvider],
        catalog: ModelCatalog,
        *,
        retry: RetryPolicy | None = None,
        budget: Budget | None = None,
        usage_sink: UsageSink | None = None,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        rand: Callable[[], float] = random.random,
    ) -> None:
        self._providers = dict(providers)
        self._catalog = catalog
        self._retry = retry or RetryPolicy()
        self.budget = budget
        self._usage_sink = usage_sink
        self._sleep = sleep
        self._rand = rand

    def bind(self, *, budget: Budget | None, usage_sink: UsageSink | None) -> LLMClient:
        """A client for one workflow/execution, sharing this client's provider connections."""
        return LLMClient(
            self._providers,
            self._catalog,
            retry=self._retry,
            budget=budget,
            usage_sink=usage_sink,
            sleep=self._sleep,
            rand=self._rand,
        )

    def available_route(self, role: AgentRole | str) -> list[ModelSpec]:
        return [s for s in self._catalog.route(role) if s.provider in self._providers]

    async def aclose(self) -> None:
        for provider in self._providers.values():
            await provider.aclose()

    # --- plain completion ------------------------------------------------------------------

    async def complete(
        self,
        role: AgentRole | str,
        messages: Sequence[Message],
        *,
        max_output_tokens: int = 2048,
        temperature: float = 0.2,
        json_mode: bool = False,
        json_schema: dict[str, Any] | None = None,
        schema_name: str = "output",
    ) -> ChatResponse:
        route = self._catalog.route(role)
        attempts = _Attempts()
        estimate = sum(estimate_tokens(m.content) for m in messages) + max_output_tokens
        for spec in route:
            provider = self._providers.get(spec.provider)
            if provider is None:
                attempts.failures.append(f"{spec.key}: provider not configured")
                continue
            request = ChatRequest(
                model=spec.model,
                messages=tuple(messages),
                temperature=temperature,
                max_output_tokens=max_output_tokens,
                json_mode=json_mode,
                json_schema=json_schema if spec.supports_json_schema else None,
                schema_name=schema_name,
            )
            response = await self._try_model(str(role), spec, provider, request, estimate, attempts)
            if response is not None:
                return response
        last = attempts.last
        summary = "; ".join(attempts.failures) or "no models in route"
        raise ProviderError(
            kind=last.kind if last else ErrorKind.UNAVAILABLE,
            message=f"all models failed for role {str(role).lower()}: {summary}",
            provider=last.provider if last else None,
            model=last.model if last else None,
            status_code=last.status_code if last else None,
        )

    async def _try_model(
        self,
        role: str,
        spec: ModelSpec,
        provider: LLMProvider,
        request: ChatRequest,
        estimate: int,
        attempts: _Attempts,
    ) -> ChatResponse | None:
        for attempt in range(self._retry.max_attempts):
            if self.budget is not None:
                self.budget.check(estimate)  # BudgetExceededError propagates, never retried
            try:
                response = await provider.complete(request)
            except ProviderError as exc:
                exc.provider = exc.provider or spec.provider
                exc.model = exc.model or spec.model
                await self._record_error(role, spec, exc)
                attempts.last = exc
                if exc.kind in TERMINAL:
                    raise
                if not exc.retryable or attempt == self._retry.max_attempts - 1:
                    attempts.failures.append(f"{spec.key}: {exc.kind} ({exc.message[:120]})")
                    return None
                delay = self._retry.delay(attempt, exc.retry_after, self._rand())
                if delay is None:
                    attempts.failures.append(
                        f"{spec.key}: {exc.kind}, Retry-After {exc.retry_after:.0f}s too long"
                    )
                    return None
                await self._sleep(delay)
                continue
            cost = spec.cost(response.usage)
            response = replace(response, cost_usd=cost)
            if self.budget is not None:
                self.budget.record(response.usage, cost)
            await self._emit(
                UsageRecord(
                    role=role,
                    provider=response.provider,
                    model=response.model,
                    usage=response.usage,
                    cost_usd=cost,
                    latency_ms=response.latency_ms,
                    status="ok",
                    request_id=response.request_id,
                )
            )
            return response
        return None  # pragma: no cover - loop always returns

    async def _record_error(self, role: str, spec: ModelSpec, exc: ProviderError) -> None:
        cost = spec.cost(exc.usage)
        if self.budget is not None and exc.usage.total_tokens:
            self.budget.record(exc.usage, cost)
        await self._emit(
            UsageRecord(
                role=role,
                provider=spec.provider,
                model=spec.model,
                usage=exc.usage,
                cost_usd=cost,
                latency_ms=0,
                status="error",
                error_kind=str(exc.kind),
                request_id=exc.request_id,
            )
        )

    async def _emit(self, record: UsageRecord) -> None:
        if self._usage_sink is not None:
            await self._usage_sink(record)

    # --- structured output -----------------------------------------------------------------

    async def structured[T: BaseModel](
        self,
        role: AgentRole | str,
        messages: Sequence[Message],
        output_model: type[T],
        *,
        max_output_tokens: int = 4096,
        temperature: float = 0.1,
    ) -> StructuredResult[T]:
        """Ask for JSON matching ``output_model``; validate; one repair re-prompt on failure."""
        schema = output_model.model_json_schema()
        convo = [Message("system", schema_instruction(schema)), *messages]
        total = Usage()
        repaired = False
        for round_no in range(2):
            response = await self.complete(
                role,
                convo,
                max_output_tokens=max_output_tokens,
                temperature=temperature,
                json_mode=True,
                json_schema=schema,
                schema_name=output_model.__name__,
            )
            total = Usage(
                total.prompt_tokens + response.usage.prompt_tokens,
                total.completion_tokens + response.usage.completion_tokens,
            )
            try:
                value = output_model.model_validate(extract_json(response.text))
            except (ValueError, ValidationError) as exc:
                problem = _describe(exc)
                if round_no == 1:
                    raise ProviderError(
                        kind=ErrorKind.INVALID_OUTPUT,
                        message=f"output did not match {output_model.__name__} after repair: "
                        f"{problem}",
                        provider=response.provider,
                        model=response.model,
                        usage=total,
                    ) from exc
                repaired = True
                convo = [
                    *convo,
                    Message("assistant", response.text[:MAX_REPAIR_ECHO]),
                    Message(
                        "user",
                        "That reply was not valid. Problems:\n"
                        f"{problem}\n"
                        "Reply again with only the corrected JSON object.",
                    ),
                ]
                continue
            return StructuredResult(value=value, response=response, usage=total, repaired=repaired)
        raise AssertionError("unreachable")  # pragma: no cover


def _describe(exc: Exception) -> str:
    if isinstance(exc, ValidationError):
        lines = [
            f"- {'.'.join(str(p) for p in e['loc']) or '(root)'}: {e['msg']}"
            for e in exc.errors()[:20]
        ]
        return "\n".join(lines)
    return f"- {exc}"
