"""Deterministic in-process provider for tests and offline demos.

It never makes network calls. Responses are scripted: a fixed queue, or a handler that
inspects the request. Nothing it returns says anything about a real model's behaviour.
"""

from __future__ import annotations

import json
from collections import deque
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field

from app.core.states import ProviderName
from app.providers.types import ChatRequest, ChatResponse, ProviderError, Usage

Scripted = str | ProviderError
Handler = Callable[[ChatRequest], Scripted]


def estimate_tokens(text: str) -> int:
    return max(1, len(text) // 4)


def _default_handler(request: ChatRequest) -> str:
    if request.json_mode:
        return json.dumps({"mock": True, "model": request.model})
    return f"[mock:{request.model}] {request.messages[-1].content[:200]}"


@dataclass
class MockProvider:
    name: ProviderName = ProviderName.MOCK
    script: deque[Scripted] = field(default_factory=deque)
    handler: Handler = _default_handler
    calls: list[ChatRequest] = field(default_factory=list)

    @classmethod
    def scripted(
        cls, items: Iterable[Scripted], name: ProviderName = ProviderName.MOCK
    ) -> MockProvider:
        return cls(name=name, script=deque(items))

    async def complete(self, request: ChatRequest) -> ChatResponse:
        self.calls.append(request)
        item = self.script.popleft() if self.script else self.handler(request)
        if isinstance(item, ProviderError):
            if item.provider is None:
                item.provider, item.model = self.name, request.model
            raise item
        prompt = "\n".join(m.content for m in request.messages)
        return ChatResponse(
            provider=self.name,
            model=request.model,
            text=item,
            usage=Usage(estimate_tokens(prompt), estimate_tokens(item)),
            finish_reason="stop",
            request_id=f"mock-{len(self.calls)}",
        )

    async def aclose(self) -> None:
        return None
