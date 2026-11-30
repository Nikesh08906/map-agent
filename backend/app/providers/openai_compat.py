"""OpenAI-compatible chat completions (Groq, OpenRouter, Mistral) over plain HTTP."""

from __future__ import annotations

from typing import Any

import httpx

from app.core.states import ProviderName
from app.providers.base import HttpProvider
from app.providers.types import ChatRequest, ChatResponse, ErrorKind, Usage


class OpenAICompatibleProvider(HttpProvider):
    def __init__(
        self,
        name: ProviderName,
        *,
        api_key: str,
        base_url: str,
        timeout: float,
        supports_json_schema: frozenset[str] = frozenset(),
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        super().__init__(base_url=base_url, timeout=timeout, transport=transport)
        self.name = name
        self._api_key = api_key
        self._json_schema_models = supports_json_schema

    def _body(self, request: ChatRequest) -> dict[str, Any]:
        body: dict[str, Any] = {
            "model": request.model,
            "messages": [{"role": m.role, "content": m.content} for m in request.messages],
            "temperature": request.temperature,
            "max_tokens": request.max_output_tokens,
        }
        if request.json_mode:
            if request.json_schema is not None and request.model in self._json_schema_models:
                body["response_format"] = {
                    "type": "json_schema",
                    "json_schema": {"name": request.schema_name, "schema": request.json_schema},
                }
            else:
                body["response_format"] = {"type": "json_object"}
        return body

    async def complete(self, request: ChatRequest) -> ChatResponse:
        body, request_id, latency_ms = await self._post(
            "chat/completions",
            model=request.model,
            json_body=self._body(request),
            headers={"Authorization": f"Bearer {self._api_key}"},
        )
        usage_raw = body.get("usage") or {}
        usage = Usage(
            prompt_tokens=int(usage_raw.get("prompt_tokens") or 0),
            completion_tokens=int(usage_raw.get("completion_tokens") or 0),
        )
        choices = body.get("choices")
        if not isinstance(choices, list) or not choices:
            raise self._error(
                ErrorKind.SERVER, "response had no choices", request.model, usage=usage
            )
        choice = choices[0]
        finish = choice.get("finish_reason")
        content = (choice.get("message") or {}).get("content")
        if finish == "content_filter":
            raise self._error(
                ErrorKind.CONTENT_FILTER,
                "output blocked by the provider's content filter",
                request.model,
                usage=usage,
            )
        if not isinstance(content, str):
            raise self._error(ErrorKind.SERVER, "response had no text", request.model, usage=usage)
        return ChatResponse(
            provider=self.name,
            model=str(body.get("model") or request.model),
            text=content,
            usage=usage,
            finish_reason=finish,
            request_id=request_id or body.get("id"),
            latency_ms=latency_ms,
        )
