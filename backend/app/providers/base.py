"""The provider protocol and shared HTTP error normalisation."""

from __future__ import annotations

import json
import time
from email.utils import parsedate_to_datetime
from typing import Any, Protocol

import httpx

from app.core.clock import utcnow
from app.core.states import ProviderName
from app.providers.types import ChatRequest, ChatResponse, ErrorKind, ProviderError

MAX_ERROR_MESSAGE = 500


class LLMProvider(Protocol):
    name: ProviderName

    async def complete(self, request: ChatRequest) -> ChatResponse:
        """One call, no retries. Raises ``ProviderError`` with a normalised kind."""
        ...

    async def aclose(self) -> None: ...


def parse_retry_after(value: str | None) -> float | None:
    """Seconds to wait, from a ``Retry-After`` header (delta-seconds or HTTP-date)."""
    if not value:
        return None
    value = value.strip()
    try:
        return max(0.0, float(value))
    except ValueError:
        pass
    try:
        when = parsedate_to_datetime(value)
    except (TypeError, ValueError):
        return None
    return max(0.0, (when - utcnow()).total_seconds())


def kind_for_status(status: int) -> ErrorKind:
    if status in (401, 403):
        return ErrorKind.AUTH
    if status == 429:
        return ErrorKind.RATE_LIMIT
    if status in (408, 504):
        return ErrorKind.TIMEOUT
    if status >= 500:
        return ErrorKind.SERVER
    if status == 404:
        return ErrorKind.UNAVAILABLE  # unknown/retired model: another route may work
    return ErrorKind.BAD_REQUEST


def error_message(response: httpx.Response) -> str:
    """Provider's error text, truncated. Never includes request headers (keys)."""
    try:
        body: Any = response.json()
    except (json.JSONDecodeError, UnicodeDecodeError):
        return response.text[:MAX_ERROR_MESSAGE] or response.reason_phrase
    err = body.get("error") if isinstance(body, dict) else None
    if isinstance(err, dict):
        msg = err.get("message") or err.get("status") or json.dumps(err)
    elif isinstance(err, str):
        msg = err
    else:
        msg = json.dumps(body)
    return str(msg)[:MAX_ERROR_MESSAGE]


class HttpProvider:
    """Common transport behaviour: one POST, timeouts and HTTP errors normalised."""

    name: ProviderName
    request_id_header = "x-request-id"

    def __init__(
        self,
        *,
        base_url: str,
        timeout: float,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._client = httpx.AsyncClient(
            base_url=base_url.rstrip("/") + "/",
            timeout=httpx.Timeout(timeout, connect=min(10.0, timeout)),
            transport=transport,
            follow_redirects=False,
        )

    async def aclose(self) -> None:
        await self._client.aclose()

    def _error(self, kind: ErrorKind, message: str, model: str, **extra: Any) -> ProviderError:
        return ProviderError(kind=kind, message=message, provider=self.name, model=model, **extra)

    async def _post(
        self, path: str, *, model: str, json_body: dict[str, Any], headers: dict[str, str]
    ) -> tuple[dict[str, Any], str | None, int]:
        started = time.monotonic()
        try:
            response = await self._client.post(path, json=json_body, headers=headers)
        except httpx.TimeoutException as exc:
            reason = f"request timed out ({type(exc).__name__})"
            raise self._error(ErrorKind.TIMEOUT, reason, model) from None
        except httpx.TransportError as exc:
            reason = f"connection failed: {type(exc).__name__}"
            raise self._error(ErrorKind.UNAVAILABLE, reason, model) from None
        latency_ms = int((time.monotonic() - started) * 1000)
        request_id = response.headers.get(self.request_id_header)
        if response.status_code >= 400:
            raise self._error(
                kind_for_status(response.status_code),
                error_message(response),
                model,
                status_code=response.status_code,
                retry_after=parse_retry_after(response.headers.get("retry-after")),
                request_id=request_id,
            )
        try:
            body = response.json()
        except (json.JSONDecodeError, UnicodeDecodeError):
            raise self._error(ErrorKind.SERVER, "response was not JSON", model) from None
        if not isinstance(body, dict):
            raise self._error(ErrorKind.SERVER, "response was not a JSON object", model)
        return body, request_id, latency_ms
