"""Real provider calls. Run explicitly with ``pytest -m live``; each test is skipped unless its
key is set (MAP_GEMINI_API_KEY, MAP_GROQ_API_KEY, ...). Never part of CI. Model names come
from MAP_LIVE_<PROVIDER>_MODEL or the defaults below, which may need updating."""

from __future__ import annotations

import os

import pytest
from pydantic import BaseModel

from app.core.config import Settings
from app.core.states import ProviderName
from app.providers.factory import build_llm_client
from app.providers.types import Message

pytestmark = pytest.mark.live

DEFAULT_MODELS = {
    ProviderName.GEMINI: "gemini-2.5-flash",
    ProviderName.GROQ: "llama-3.3-70b-versatile",
    ProviderName.OPENROUTER: "meta-llama/llama-3.3-70b-instruct:free",
    ProviderName.MISTRAL: "mistral-small-latest",
}


class Capital(BaseModel):
    country: str
    capital: str


def _client_for(provider: ProviderName):  # type: ignore[no-untyped-def]
    key_var = f"MAP_{provider}_API_KEY"
    if not os.environ.get(key_var):
        pytest.skip(f"{key_var} not set")
    model = os.environ.get(f"MAP_LIVE_{provider}_MODEL", DEFAULT_MODELS[provider])
    settings = Settings(llm_routes={"default": [f"{provider}:{model}"]})
    return build_llm_client(settings)


@pytest.mark.parametrize("provider", list(DEFAULT_MODELS))
async def test_live_completion(provider: ProviderName) -> None:
    client = _client_for(provider)
    try:
        resp = await client.complete(
            "analysis", [Message("user", "Reply with the single word: pong")], max_output_tokens=20
        )
        assert "pong" in resp.text.lower()
        assert resp.usage.prompt_tokens > 0
        assert resp.usage.completion_tokens > 0
    finally:
        await client.aclose()


@pytest.mark.parametrize("provider", list(DEFAULT_MODELS))
async def test_live_structured_output(provider: ProviderName) -> None:
    client = _client_for(provider)
    try:
        result = await client.structured(
            "analysis", [Message("user", "What is the capital of France?")], Capital
        )
        assert result.value.capital.lower() == "paris"
    finally:
        await client.aclose()
