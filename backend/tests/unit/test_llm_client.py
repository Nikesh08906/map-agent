"""LLMClient routing, retry, fallback, budget and structured-output behaviour (MockProvider)."""

from __future__ import annotations

from decimal import Decimal

import pytest
from pydantic import BaseModel, Field

from app.core.config import Environment, Settings
from app.core.states import AgentRole, ProviderName
from app.providers.budget import Budget
from app.providers.catalog import ModelCatalog, parse_model_ref
from app.providers.client import LLMClient, RetryPolicy, UsageRecord, extract_json
from app.providers.factory import build_llm_client
from app.providers.mock import MockProvider
from app.providers.types import BudgetExceededError, ErrorKind, Message, ProviderError

G, Q = ProviderName.GEMINI, ProviderName.GROQ
ROUTES = {"default": ["GEMINI:g-1", "GROQ:q-1"], "report": ["GROQ:q-big"]}
ASK = [Message("user", "hello")]


def err(kind: ErrorKind, retry_after: float | None = None) -> ProviderError:
    return ProviderError(kind=kind, message=str(kind), retry_after=retry_after)


class Harness:
    def __init__(
        self,
        gemini: list[str | ProviderError] | None = None,
        groq: list[str | ProviderError] | None = None,
        *,
        models: dict[str, dict[str, float | int | bool]] | None = None,
        budget: Budget | None = None,
        max_attempts: int = 3,
    ) -> None:
        self.sleeps: list[float] = []
        self.records: list[UsageRecord] = []
        self.gemini = MockProvider.scripted(gemini or [], name=G)
        self.groq = MockProvider.scripted(groq or [], name=Q)
        providers = {}
        if gemini is not None:
            providers[G] = self.gemini
        if groq is not None:
            providers[Q] = self.groq

        async def sleep(seconds: float) -> None:
            self.sleeps.append(seconds)

        async def sink(record: UsageRecord) -> None:
            self.records.append(record)

        self.client = LLMClient(
            providers,
            ModelCatalog(ROUTES, models),
            retry=RetryPolicy(max_attempts=max_attempts, backoff_base=1, backoff_max=8),
            budget=budget,
            usage_sink=sink,
            sleep=sleep,
            rand=lambda: 1.0,  # jitter at its maximum, so delays are exact
        )


# --- routing, retries and fallback ----------------------------------------------------------


async def test_first_model_success() -> None:
    h = Harness(gemini=["ok"], groq=[])
    resp = await h.client.complete(AgentRole.ANALYSIS, ASK)
    assert (resp.provider, resp.model, resp.text) == (G, "g-1", "ok")
    assert h.groq.calls == []
    assert [r.status for r in h.records] == ["ok"]


async def test_role_specific_route() -> None:
    h = Harness(gemini=[], groq=["report"])
    resp = await h.client.complete(AgentRole.REPORT, ASK)
    assert (resp.provider, resp.model) == (Q, "q-big")
    assert h.gemini.calls == []


@pytest.mark.parametrize("kind", [ErrorKind.RATE_LIMIT, ErrorKind.SERVER, ErrorKind.TIMEOUT])
async def test_retryable_errors_back_off_then_succeed(kind: ErrorKind) -> None:
    h = Harness(gemini=[err(kind), err(kind), "ok"], groq=[])
    resp = await h.client.complete("analysis", ASK)
    assert resp.text == "ok"
    assert h.sleeps == [1, 2]  # exponential: base·2^attempt
    assert len(h.gemini.calls) == 3
    assert [r.status for r in h.records] == ["error", "error", "ok"]
    assert h.records[0].error_kind == str(kind)


async def test_retry_after_is_honoured() -> None:
    h = Harness(gemini=[err(ErrorKind.RATE_LIMIT, retry_after=4.5), "ok"], groq=[])
    await h.client.complete("analysis", ASK)
    assert h.sleeps == [4.5]


async def test_long_retry_after_falls_back_without_waiting() -> None:
    h = Harness(gemini=[err(ErrorKind.RATE_LIMIT, retry_after=600)], groq=["from groq"])
    resp = await h.client.complete("analysis", ASK)
    assert resp.provider is Q
    assert h.sleeps == []


async def test_exhausted_retries_fall_back() -> None:
    h = Harness(gemini=[err(ErrorKind.SERVER)] * 3, groq=["from groq"])
    resp = await h.client.complete("analysis", ASK)
    assert resp.provider is Q
    assert len(h.gemini.calls) == 3


@pytest.mark.parametrize("kind", [ErrorKind.AUTH, ErrorKind.UNAVAILABLE])
async def test_non_retryable_model_errors_fall_back_immediately(kind: ErrorKind) -> None:
    h = Harness(gemini=[err(kind)], groq=["from groq"])
    resp = await h.client.complete("analysis", ASK)
    assert resp.provider is Q
    assert len(h.gemini.calls) == 1
    assert h.sleeps == []


@pytest.mark.parametrize("kind", [ErrorKind.BAD_REQUEST, ErrorKind.CONTENT_FILTER])
async def test_request_errors_stop_without_fallback(kind: ErrorKind) -> None:
    h = Harness(gemini=[err(kind)], groq=["never"])
    with pytest.raises(ProviderError) as info:
        await h.client.complete("analysis", ASK)
    assert info.value.kind is kind
    assert h.groq.calls == []


async def test_unconfigured_provider_is_skipped() -> None:
    h = Harness(gemini=None, groq=["from groq"])
    resp = await h.client.complete("analysis", ASK)
    assert resp.provider is Q
    assert [s.key for s in h.client.available_route("analysis")] == ["GROQ:q-1"]


async def test_all_models_failing_reports_every_reason() -> None:
    h = Harness(gemini=[err(ErrorKind.AUTH)], groq=[err(ErrorKind.SERVER)] * 3)
    with pytest.raises(ProviderError) as info:
        await h.client.complete("analysis", ASK)
    assert info.value.kind is ErrorKind.SERVER
    assert "GEMINI:g-1: auth" in info.value.message
    assert "GROQ:q-1: server" in info.value.message


async def test_no_configured_provider_is_unavailable() -> None:
    h = Harness()
    with pytest.raises(ProviderError) as info:
        await h.client.complete("analysis", ASK)
    assert info.value.kind is ErrorKind.UNAVAILABLE
    assert "provider not configured" in info.value.message


def test_jitter_and_backoff_cap() -> None:
    policy = RetryPolicy(backoff_base=1, backoff_max=8)
    assert policy.delay(0, None, 0.0) == 0.5
    assert policy.delay(0, None, 1.0) == 1
    assert policy.delay(10, None, 1.0) == 8


# --- usage, cost and budgets -----------------------------------------------------------------


async def test_cost_is_computed_from_configured_prices() -> None:
    models: dict[str, dict[str, float | int | bool]] = {
        "GEMINI:g-1": {"input_cost_per_mtok": 0.30, "output_cost_per_mtok": 2.50}
    }
    budget = Budget()
    h = Harness(gemini=["x" * 400], groq=[], models=models, budget=budget)
    resp = await h.client.complete("analysis", [Message("user", "y" * 4000)])
    expected = (Decimal(1000) * Decimal("0.3") + Decimal(100) * Decimal("2.5")) / 1_000_000
    assert resp.cost_usd == expected
    assert h.records[0].cost_usd == expected
    assert budget.used_tokens == 1100
    assert budget.used_cost_usd == expected
    assert not budget.cost_incomplete


async def test_unknown_prices_are_reported_not_guessed() -> None:
    budget = Budget()
    h = Harness(gemini=["ok"], groq=[], budget=budget)
    resp = await h.client.complete("analysis", ASK)
    assert resp.cost_usd is None
    assert budget.cost_incomplete


async def test_token_budget_blocks_the_call_before_it_is_made() -> None:
    h = Harness(gemini=["ok"], groq=[], budget=Budget(max_tokens=100))
    with pytest.raises(BudgetExceededError) as info:
        await h.client.complete("analysis", ASK, max_output_tokens=500)
    assert info.value.dimension == "token"
    assert h.gemini.calls == []


async def test_budget_accumulates_across_calls() -> None:
    budget = Budget(max_tokens=2100)
    h = Harness(gemini=["a" * 4000, "b"], groq=[], budget=budget)
    await h.client.complete("analysis", ASK, max_output_tokens=1000)
    with pytest.raises(BudgetExceededError):
        await h.client.complete("analysis", ASK, max_output_tokens=1100)
    assert len(h.gemini.calls) == 1


async def test_cost_budget() -> None:
    models: dict[str, dict[str, float | int | bool]] = {
        "GEMINI:g-1": {"input_cost_per_mtok": 1_000_000, "output_cost_per_mtok": 0}
    }
    h = Harness(gemini=["ok", "ok"], groq=[], models=models, budget=Budget(max_cost_usd=Decimal(1)))
    await h.client.complete("analysis", ASK)
    with pytest.raises(BudgetExceededError) as info:
        await h.client.complete("analysis", ASK)
    assert info.value.dimension == "cost"


async def test_time_budget() -> None:
    now = [0.0]
    budget = Budget(max_seconds=60, clock=lambda: now[0])
    h = Harness(gemini=["ok", "ok"], groq=[], budget=budget)
    await h.client.complete("analysis", ASK)
    now[0] = 61
    with pytest.raises(BudgetExceededError) as info:
        await h.client.complete("analysis", ASK)
    assert info.value.dimension == "time"


async def test_budget_is_checked_before_each_retry() -> None:
    now = [0.0]
    budget = Budget(max_seconds=60, clock=lambda: now[0])
    h = Harness(gemini=[err(ErrorKind.SERVER), "ok"], groq=[], budget=budget)

    async def slow_sleep(seconds: float) -> None:
        now[0] += 100

    h.client._sleep = slow_sleep
    with pytest.raises(BudgetExceededError):
        await h.client.complete("analysis", ASK)
    assert len(h.gemini.calls) == 1


# --- structured output -----------------------------------------------------------------------


class Finding(BaseModel):
    title: str
    score: int = Field(ge=0, le=10)


async def test_structured_output_valid_first_time() -> None:
    h = Harness(gemini=['{"title": "t", "score": 3}'], groq=[])
    result = await h.client.structured("analysis", ASK, Finding)
    assert result.value == Finding(title="t", score=3)
    assert not result.repaired
    request = h.gemini.calls[0]
    assert request.json_mode
    assert request.messages[0].role == "system"
    assert '"score"' in request.messages[0].content  # schema is in the prompt
    assert request.json_schema is None  # model not marked as supporting native schemas


async def test_native_schema_is_sent_when_model_supports_it() -> None:
    models: dict[str, dict[str, float | int | bool]] = {
        "GEMINI:g-1": {"supports_json_schema": True}
    }
    h = Harness(gemini=['{"title": "t", "score": 3}'], groq=[], models=models)
    await h.client.structured("analysis", ASK, Finding)
    assert h.gemini.calls[0].json_schema == Finding.model_json_schema()


async def test_structured_output_tolerates_fences_and_prose() -> None:
    h = Harness(gemini=['Sure!\n```json\n{"title": "t", "score": 1}\n```'], groq=[])
    result = await h.client.structured("analysis", ASK, Finding)
    assert result.value.score == 1


async def test_structured_output_repairs_once() -> None:
    h = Harness(gemini=['{"title": "t", "score": 99}', '{"title": "t", "score": 9}'], groq=[])
    result = await h.client.structured("analysis", ASK, Finding)
    assert result.value.score == 9
    assert result.repaired
    repair = h.gemini.calls[1].messages
    assert repair[-2].role == "assistant"
    assert "score" in repair[-1].content
    assert "less than or equal to 10" in repair[-1].content
    assert result.usage.total_tokens > result.response.usage.total_tokens


async def test_structured_output_fails_after_one_repair() -> None:
    h = Harness(gemini=["not json", "still not json", "never asked"], groq=[])
    with pytest.raises(ProviderError) as info:
        await h.client.structured("analysis", ASK, Finding)
    assert info.value.kind is ErrorKind.INVALID_OUTPUT
    assert len(h.gemini.calls) == 2


def test_extract_json() -> None:
    assert extract_json('{"a": 1}') == {"a": 1}
    assert extract_json('```\n{"a": 1}\n```') == {"a": 1}
    assert extract_json('Result: {"a": {"b": 2}} done') == {"a": {"b": 2}}
    with pytest.raises(ValueError, match="no JSON object"):
        extract_json("nothing here")


# --- catalog and factory ---------------------------------------------------------------------


def test_model_refs() -> None:
    assert parse_model_ref("groq:llama-3") == (Q, "llama-3")
    assert parse_model_ref("OPENROUTER:meta/llama:free") == (
        ProviderName.OPENROUTER,
        "meta/llama:free",
    )
    with pytest.raises(ValueError, match="unknown provider"):
        parse_model_ref("openai:gpt")
    with pytest.raises(ValueError, match="PROVIDER:model"):
        parse_model_ref("gemini")


def test_catalog_validation() -> None:
    with pytest.raises(ValueError, match="default"):
        ModelCatalog({"report": ["GROQ:x"]})
    with pytest.raises(ValueError, match="unknown agent role"):
        ModelCatalog({"default": ["GROQ:x"], "chef": ["GROQ:y"]})
    with pytest.raises(ValueError, match="empty"):
        ModelCatalog({"default": []})
    with pytest.raises(ValueError, match="unknown llm_models fields"):
        ModelCatalog({"default": ["GROQ:x"]}, {"GROQ:x": {"price": 1}})


def _settings(**kw: object) -> Settings:
    return Settings(environment=Environment.TEST, _env_file=None, **kw)  # type: ignore[call-arg, arg-type]


def test_factory_builds_only_configured_providers() -> None:
    client = build_llm_client(_settings())
    assert client.available_route("analysis") == []
    client = build_llm_client(_settings(groq_api_key="gk", gemini_api_key=""))
    assert [s.provider for s in client.available_route("analysis")] == [Q]
    assert "gk" not in repr(_settings(groq_api_key="gk"))


async def test_mock_provider_only_when_enabled() -> None:
    settings = _settings(llm_mock_enabled=True, llm_routes={"default": ["MOCK:mock-1"]})
    client = build_llm_client(settings)
    resp = await client.complete("analysis", ASK)
    assert resp.provider is ProviderName.MOCK
    assert resp.text.startswith("[mock:mock-1]")
    with pytest.raises(ValueError, match="MOCK_ENABLED"):
        Settings(
            environment=Environment.PRODUCTION,
            jwt_secret="x" * 40,
            llm_mock_enabled=True,
            _env_file=None,  # type: ignore[call-arg]
        ).validate_for_production()


def test_routes_and_models_from_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MAP_LLM_ROUTES", '{"default": ["GROQ:a"], "manager": ["GEMINI:b"]}')
    monkeypatch.setenv("MAP_LLM_MODELS", '{"GEMINI:b": {"input_cost_per_mtok": 0.1}}')
    settings = Settings(_env_file=None)  # type: ignore[call-arg]
    client = build_llm_client(settings)
    assert client._catalog.route(AgentRole.MANAGER)[0].input_cost_per_mtok == Decimal("0.1")
    assert client._catalog.route(AgentRole.DATA)[0].model == "a"
