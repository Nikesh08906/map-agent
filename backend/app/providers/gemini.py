"""Google Gemini ``generateContent`` over plain HTTP (no SDK)."""

from __future__ import annotations

from typing import Any

import httpx

from app.core.states import ProviderName
from app.providers.base import HttpProvider
from app.providers.types import ChatRequest, ChatResponse, ErrorKind, Usage

BLOCKED_FINISH_REASONS = frozenset(
    {"SAFETY", "RECITATION", "BLOCKLIST", "PROHIBITED_CONTENT", "SPII"}
)


class GeminiProvider(HttpProvider):
    name = ProviderName.GEMINI
    request_id_header = "x-goog-request-id"

    def __init__(
        self,
        *,
        api_key: str,
        base_url: str,
        timeout: float,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        super().__init__(base_url=base_url, timeout=timeout, transport=transport)
        self._api_key = api_key

    @staticmethod
    def _body(request: ChatRequest) -> dict[str, Any]:
        system = [m.content for m in request.messages if m.role == "system"]
        contents = [
            {"role": "model" if m.role == "assistant" else "user", "parts": [{"text": m.content}]}
            for m in request.messages
            if m.role != "system"
        ]
        config: dict[str, Any] = {
            "temperature": request.temperature,
            "maxOutputTokens": request.max_output_tokens,
        }
        if request.json_mode:
            # The schema itself is given in the prompt and validated by the client; Gemini's
            # native schema dialect is a restricted subset that rejects many Pydantic schemas.
            config["responseMimeType"] = "application/json"
        body: dict[str, Any] = {"contents": contents, "generationConfig": config}
        if system:
            body["systemInstruction"] = {"parts": [{"text": "\n\n".join(system)}]}
        return body

    async def complete(self, request: ChatRequest) -> ChatResponse:
        # The key goes in a header, never the URL, so it can't leak into access logs.
        body, request_id, latency_ms = await self._post(
            f"v1beta/models/{request.model}:generateContent",
            model=request.model,
            json_body=self._body(request),
            headers={"x-goog-api-key": self._api_key},
        )
        meta = body.get("usageMetadata") or {}
        usage = Usage(
            prompt_tokens=int(meta.get("promptTokenCount") or 0),
            completion_tokens=int(meta.get("candidatesTokenCount") or 0)
            + int(meta.get("thoughtsTokenCount") or 0),
        )
        block = (body.get("promptFeedback") or {}).get("blockReason")
        if block:
            raise self._error(
                ErrorKind.CONTENT_FILTER, f"prompt blocked: {block}", request.model, usage=usage
            )
        candidates = body.get("candidates")
        if not isinstance(candidates, list) or not candidates:
            raise self._error(
                ErrorKind.SERVER, "response had no candidates", request.model, usage=usage
            )
        candidate = candidates[0]
        finish = candidate.get("finishReason")
        if finish in BLOCKED_FINISH_REASONS:
            raise self._error(
                ErrorKind.CONTENT_FILTER, f"output blocked: {finish}", request.model, usage=usage
            )
        parts = (candidate.get("content") or {}).get("parts") or []
        text = "".join(
            p.get("text", "") for p in parts if isinstance(p, dict) and not p.get("thought")
        )
        if not text:
            raise self._error(ErrorKind.SERVER, "response had no text", request.model, usage=usage)
        return ChatResponse(
            provider=self.name,
            model=str(body.get("modelVersion") or request.model),
            text=text,
            usage=usage,
            finish_reason=finish,
            request_id=request_id or body.get("responseId"),
            latency_ms=latency_ms,
        )
