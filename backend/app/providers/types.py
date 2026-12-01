"""Provider-neutral request/response types and the normalised error taxonomy."""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
from enum import StrEnum
from typing import Any, Literal

from app.core.states import ProviderName

Role = Literal["system", "user", "assistant"]


@dataclass(frozen=True, slots=True)
class Message:
    role: Role
    content: str


@dataclass(frozen=True, slots=True)
class ChatRequest:
    model: str
    messages: tuple[Message, ...]
    temperature: float = 0.2
    max_output_tokens: int = 2048
    # When set, the provider is asked for a JSON object. ``json_schema`` is passed natively
    # where the model supports it; the client always validates the result itself.
    json_mode: bool = False
    json_schema: dict[str, Any] | None = None
    schema_name: str = "output"


@dataclass(frozen=True, slots=True)
class Usage:
    prompt_tokens: int = 0
    completion_tokens: int = 0

    @property
    def total_tokens(self) -> int:
        return self.prompt_tokens + self.completion_tokens


@dataclass(frozen=True, slots=True)
class ChatResponse:
    provider: ProviderName
    model: str
    text: str
    usage: Usage
    finish_reason: str | None = None
    request_id: str | None = None
    latency_ms: int = 0
    cost_usd: Decimal | None = None


class ErrorKind(StrEnum):
    RATE_LIMIT = "rate_limit"
    TIMEOUT = "timeout"
    SERVER = "server"
    AUTH = "auth"
    BAD_REQUEST = "bad_request"
    CONTENT_FILTER = "content_filter"
    INVALID_OUTPUT = "invalid_output"
    UNAVAILABLE = "unavailable"  # not configured, network unreachable, or no route left


# Worth retrying on the same model.
RETRYABLE = frozenset({ErrorKind.RATE_LIMIT, ErrorKind.TIMEOUT, ErrorKind.SERVER})
# The request itself is the problem: another model won't help, so don't fall back.
TERMINAL = frozenset({ErrorKind.BAD_REQUEST, ErrorKind.CONTENT_FILTER})


@dataclass(slots=True)
class ProviderError(Exception):
    kind: ErrorKind
    message: str
    provider: ProviderName | None = None
    model: str | None = None
    status_code: int | None = None
    retry_after: float | None = None
    request_id: str | None = None
    usage: Usage = field(default_factory=Usage)

    def __post_init__(self) -> None:
        Exception.__init__(self, self.message)

    @property
    def retryable(self) -> bool:
        return self.kind in RETRYABLE

    def __str__(self) -> str:
        where = f"{self.provider}:{self.model}" if self.provider else "provider"
        return f"{where} {self.kind}: {self.message}"


class BudgetExceededError(Exception):
    """A workflow budget (tokens, cost or wall-clock time) would be exceeded."""

    def __init__(self, dimension: str, limit: object, would_be: object) -> None:
        super().__init__(f"{dimension} budget exceeded: limit {limit}, would be {would_be}")
        self.dimension = dimension
        self.limit = limit
        self.would_be = would_be
