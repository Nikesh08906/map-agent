"""Provider adapters against a mock HTTP transport (no network). These check our request
building and error normalisation; they say nothing about the real APIs' current behaviour,
which only the ``live`` suite can check."""

from __future__ import annotations

import json
from collections.abc import Callable
from datetime import timedelta
from email.utils import format_datetime
from typing import Any

import httpx
import pytest

from app.core.clock import utcnow
from app.core.states import ProviderName
from app.providers.base import parse_retry_after
from app.providers.gemini import GeminiProvider
from app.providers.openai_compat import OpenAICompatibleProvider
from app.providers.types import ChatRequest, ErrorKind, Message, ProviderError

KEY = "sk-test-secret-value"
Responder = Callable[[httpx.Request], httpx.Response]


class Recorder:
    def __init__(self, responder: Responder) -> None:
        self.responder = responder
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        return self.responder(request)

    @property
    def last_json(self) -> dict[str, Any]:
        body: dict[str, Any] = json.loads(self.requests[-1].content)
        return body


def _request(**kw: Any) -> ChatRequest:
    defaults: dict[str, Any] = {
        "model": "m-1",
        "messages": (Message("system", "be brief"), Message("user", "hello")),
    }
    defaults.update(kw)
    return ChatRequest(**defaults)


def openai(responder: Responder, **kw: Any) -> tuple[OpenAICompatibleProvider, Recorder]:
    rec = Recorder(responder)
    provider = OpenAICompatibleProvider(
        ProviderName.GROQ,
        api_key=KEY,
        base_url="https://groq.test/openai/v1",
        timeout=5,
        transport=httpx.MockTransport(rec),
        **kw,
    )
    return provider, rec


def gemini(responder: Responder) -> tuple[GeminiProvider, Recorder]:
    rec = Recorder(responder)
    provider = GeminiProvider(
        api_key=KEY, base_url="https://gemini.test", timeout=5, transport=httpx.MockTransport(rec)
    )
    return provider, rec


OPENAI_OK = {
    "id": "chatcmpl-1",
    "model": "m-1",
    "choices": [{"message": {"role": "assistant", "content": "hi"}, "finish_reason": "stop"}],
    "usage": {"prompt_tokens": 12, "completion_tokens": 3},
}
GEMINI_OK = {
    "candidates": [
        {
            "content": {"parts": [{"text": "thinking...", "thought": True}, {"text": "hi"}]},
            "finishReason": "STOP",
        }
    ],
    "usageMetadata": {"promptTokenCount": 10, "candidatesTokenCount": 2, "thoughtsTokenCount": 5},
    "modelVersion": "m-1-001",
    "responseId": "resp-1",
}


# --- OpenAI-compatible ---------------------------------------------------------------------


async def test_openai_request_and_response() -> None:
    provider, rec = openai(lambda r: httpx.Response(200, json=OPENAI_OK))
    resp = await provider.complete(_request(temperature=0.5, max_output_tokens=99))
    req = rec.requests[0]
    assert str(req.url) == "https://groq.test/openai/v1/chat/completions"
    assert req.headers["authorization"] == f"Bearer {KEY}"
    body = rec.last_json
    assert body["model"] == "m-1"
    assert body["messages"][0] == {"role": "system", "content": "be brief"}
    assert body["max_tokens"] == 99
    assert body["temperature"] == 0.5
    assert "response_format" not in body
    assert resp.text == "hi"
    assert resp.provider is ProviderName.GROQ
    assert (resp.usage.prompt_tokens, resp.usage.completion_tokens) == (12, 3)
    assert resp.request_id == "chatcmpl-1"
    await provider.aclose()


async def test_openai_json_mode_uses_schema_only_for_capable_models() -> None:
    schema = {"type": "object"}
    provider, rec = openai(
        lambda r: httpx.Response(200, json=OPENAI_OK), supports_json_schema=frozenset({"m-1"})
    )
    await provider.complete(_request(json_mode=True, json_schema=schema, schema_name="Plan"))
    assert rec.last_json["response_format"] == {
        "type": "json_schema",
        "json_schema": {"name": "Plan", "schema": schema},
    }
    await provider.complete(_request(model="m-2", json_mode=True, json_schema=schema))
    assert rec.last_json["response_format"] == {"type": "json_object"}


@pytest.mark.parametrize(
    ("status", "kind"),
    [
        (400, ErrorKind.BAD_REQUEST),
        (401, ErrorKind.AUTH),
        (403, ErrorKind.AUTH),
        (404, ErrorKind.UNAVAILABLE),
        (408, ErrorKind.TIMEOUT),
        (413, ErrorKind.BAD_REQUEST),
        (422, ErrorKind.BAD_REQUEST),
        (429, ErrorKind.RATE_LIMIT),
        (500, ErrorKind.SERVER),
        (502, ErrorKind.SERVER),
        (503, ErrorKind.SERVER),
        (504, ErrorKind.TIMEOUT),
    ],
)
async def test_http_errors_are_normalised(status: int, kind: ErrorKind) -> None:
    body = {"error": {"message": "nope", "type": "x"}}
    for make in (openai, gemini):
        provider, _ = make(lambda r, b=body: httpx.Response(status, json=b))  # type: ignore[operator]
        with pytest.raises(ProviderError) as info:
            await provider.complete(_request())
        err = info.value
        assert err.kind is kind
        assert err.status_code == status
        assert err.message == "nope"
        assert KEY not in str(err)


async def test_rate_limit_carries_retry_after() -> None:
    provider, _ = openai(
        lambda r: httpx.Response(429, headers={"retry-after": "7"}, json={"error": "slow down"})
    )
    with pytest.raises(ProviderError) as info:
        await provider.complete(_request())
    assert info.value.kind is ErrorKind.RATE_LIMIT
    assert info.value.retryable
    assert info.value.retry_after == 7
    assert info.value.message == "slow down"


def test_parse_retry_after_formats() -> None:
    assert parse_retry_after("3") == 3
    assert parse_retry_after("1.5") == 1.5
    assert parse_retry_after(None) is None
    assert parse_retry_after("soon") is None
    future = format_datetime(utcnow() + timedelta(seconds=30), usegmt=True)
    delay = parse_retry_after(future)
    assert delay is not None
    assert 25 <= delay <= 31
    past = format_datetime(utcnow() - timedelta(seconds=30), usegmt=True)
    assert parse_retry_after(past) == 0


async def test_timeouts_and_connection_failures() -> None:
    def timeout(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("slow", request=request)

    def refused(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    for make in (openai, gemini):
        provider, _ = make(timeout)
        with pytest.raises(ProviderError) as info:
            await provider.complete(_request())
        assert info.value.kind is ErrorKind.TIMEOUT
        provider, _ = make(refused)
        with pytest.raises(ProviderError) as info:
            await provider.complete(_request())
        assert info.value.kind is ErrorKind.UNAVAILABLE


@pytest.mark.parametrize(
    ("response", "kind"),
    [
        (httpx.Response(200, text="<html>gateway</html>"), ErrorKind.SERVER),
        (httpx.Response(200, json=[1, 2]), ErrorKind.SERVER),
        (httpx.Response(200, json={"choices": []}), ErrorKind.SERVER),
        (
            httpx.Response(
                200,
                json={"choices": [{"message": {"content": None}, "finish_reason": "stop"}]},
            ),
            ErrorKind.SERVER,
        ),
        (
            httpx.Response(
                200,
                json={
                    "choices": [{"message": {"content": ""}, "finish_reason": "content_filter"}],
                    "usage": {"prompt_tokens": 5, "completion_tokens": 0},
                },
            ),
            ErrorKind.CONTENT_FILTER,
        ),
    ],
)
async def test_openai_malformed_or_blocked_responses(
    response: httpx.Response, kind: ErrorKind
) -> None:
    provider, _ = openai(lambda r: response)
    with pytest.raises(ProviderError) as info:
        await provider.complete(_request())
    assert info.value.kind is kind


# --- Gemini ---------------------------------------------------------------------------------


async def test_gemini_request_and_response() -> None:
    provider, rec = gemini(lambda r: httpx.Response(200, json=GEMINI_OK))
    messages = (
        Message("system", "be brief"),
        Message("user", "q1"),
        Message("assistant", "a1"),
        Message("user", "q2"),
    )
    resp = await provider.complete(_request(messages=messages, json_mode=True))
    req = rec.requests[0]
    assert str(req.url) == "https://gemini.test/v1beta/models/m-1:generateContent"
    assert KEY not in str(req.url)  # key in a header, never the URL
    assert req.headers["x-goog-api-key"] == KEY
    body = rec.last_json
    assert body["systemInstruction"] == {"parts": [{"text": "be brief"}]}
    assert [c["role"] for c in body["contents"]] == ["user", "model", "user"]
    assert body["generationConfig"]["responseMimeType"] == "application/json"
    assert resp.text == "hi"  # thought parts are not returned as output
    assert (resp.usage.prompt_tokens, resp.usage.completion_tokens) == (10, 7)
    assert resp.model == "m-1-001"
    assert resp.request_id == "resp-1"


@pytest.mark.parametrize(
    ("body", "kind"),
    [
        ({"promptFeedback": {"blockReason": "SAFETY"}}, ErrorKind.CONTENT_FILTER),
        (
            {"candidates": [{"finishReason": "SAFETY", "content": {"parts": []}}]},
            ErrorKind.CONTENT_FILTER,
        ),
        ({"candidates": []}, ErrorKind.SERVER),
        ({"candidates": [{"finishReason": "STOP", "content": {"parts": []}}]}, ErrorKind.SERVER),
    ],
)
async def test_gemini_blocked_or_empty(body: dict[str, Any], kind: ErrorKind) -> None:
    provider, _ = gemini(lambda r: httpx.Response(200, json=body))
    with pytest.raises(ProviderError) as info:
        await provider.complete(_request())
    assert info.value.kind is kind


async def test_gemini_error_status_text_body() -> None:
    provider, _ = gemini(lambda r: httpx.Response(500, text="upstream exploded"))
    with pytest.raises(ProviderError) as info:
        await provider.complete(_request())
    assert info.value.kind is ErrorKind.SERVER
    assert info.value.message == "upstream exploded"
