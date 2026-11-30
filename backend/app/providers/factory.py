"""Build the configured providers and the shared LLMClient from settings."""

from __future__ import annotations

from collections.abc import Mapping

import httpx

from app.core.config import Settings
from app.core.states import ProviderName
from app.providers.base import LLMProvider
from app.providers.catalog import ModelCatalog
from app.providers.client import LLMClient, RetryPolicy
from app.providers.gemini import GeminiProvider
from app.providers.mock import MockProvider
from app.providers.openai_compat import OpenAICompatibleProvider


def build_catalog(settings: Settings) -> ModelCatalog:
    return ModelCatalog(settings.llm_routes, settings.llm_models)


def configured_providers(settings: Settings) -> frozenset[ProviderName]:
    """Providers that have credentials (or the mock, when enabled), without creating clients."""
    keys = {
        ProviderName.GEMINI: settings.gemini_api_key,
        ProviderName.GROQ: settings.groq_api_key,
        ProviderName.OPENROUTER: settings.openrouter_api_key,
        ProviderName.MISTRAL: settings.mistral_api_key,
    }
    names = {name for name, key in keys.items() if key}
    if settings.llm_mock_enabled:
        names.add(ProviderName.MOCK)
    return frozenset(names)


def build_providers(
    settings: Settings,
    catalog: ModelCatalog,
    *,
    transports: Mapping[ProviderName, httpx.AsyncBaseTransport] | None = None,
) -> dict[ProviderName, LLMProvider]:
    """Only providers with a key (or the mock, when enabled) are created; the rest are skipped
    by routing, which then falls back or reports the provider as unavailable."""
    transports = transports or {}
    timeout = settings.llm_timeout_seconds
    schema_models: dict[ProviderName, frozenset[str]] = {}
    for spec in catalog.specs():
        if spec.supports_json_schema:
            schema_models[spec.provider] = schema_models.get(spec.provider, frozenset()) | {
                spec.model
            }
    providers: dict[ProviderName, LLMProvider] = {}
    if settings.gemini_api_key:
        providers[ProviderName.GEMINI] = GeminiProvider(
            api_key=settings.gemini_api_key.get_secret_value(),
            base_url=settings.gemini_base_url,
            timeout=timeout,
            transport=transports.get(ProviderName.GEMINI),
        )
    compat = {
        ProviderName.GROQ: (settings.groq_api_key, settings.groq_base_url),
        ProviderName.OPENROUTER: (settings.openrouter_api_key, settings.openrouter_base_url),
        ProviderName.MISTRAL: (settings.mistral_api_key, settings.mistral_base_url),
    }
    for name, (key, url) in compat.items():
        if key:
            providers[name] = OpenAICompatibleProvider(
                name,
                api_key=key.get_secret_value(),
                base_url=url,
                timeout=timeout,
                supports_json_schema=schema_models.get(name, frozenset()),
                transport=transports.get(name),
            )
    if settings.llm_mock_enabled:
        providers[ProviderName.MOCK] = MockProvider()
    return providers


def build_llm_client(
    settings: Settings,
    *,
    transports: Mapping[ProviderName, httpx.AsyncBaseTransport] | None = None,
) -> LLMClient:
    catalog = build_catalog(settings)
    return LLMClient(
        build_providers(settings, catalog, transports=transports),
        catalog,
        retry=RetryPolicy(
            max_attempts=settings.llm_max_attempts,
            backoff_base=settings.llm_backoff_base_seconds,
            backoff_max=settings.llm_backoff_max_seconds,
            max_retry_after=settings.llm_max_retry_after_seconds,
        ),
    )
