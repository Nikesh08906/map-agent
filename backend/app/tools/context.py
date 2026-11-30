"""ToolContext: the only way agents invoke tools.

Order of checks for every call: allow-list → input validation → approval policy (a grant
must exist for the hash of this exact input) → run with timeout → output validation → event.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import time
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from typing import Any, Protocol

from pydantic import BaseModel, ValidationError

from app.tools.base import (
    ApprovalRequiredError,
    Tool,
    ToolError,
    ToolNotAllowedError,
    ToolRuntime,
)


def params_hash(tool: str, payload: BaseModel) -> str:
    canonical = json.dumps(
        {"tool": tool, "input": payload.model_dump(mode="json")},
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(canonical.encode()).hexdigest()


class ApprovalChecker(Protocol):
    async def is_approved(self, tool: str, params_hash: str) -> bool: ...


@dataclass(frozen=True, slots=True)
class ToolCallEvent:
    tool: str
    status: str  # ok | error | denied | approval_required
    duration_ms: int
    input_summary: dict[str, Any]
    params_hash: str | None = None
    error_code: str | None = None
    error_message: str | None = None


EventSink = Callable[[ToolCallEvent], Awaitable[None]]


class ToolContext:
    def __init__(
        self,
        tools: Mapping[str, Tool[Any, Any]],
        runtime: ToolRuntime,
        *,
        allowed: frozenset[str],
        approvals: ApprovalChecker | None = None,
        on_event: EventSink | None = None,
    ) -> None:
        self._tools = dict(tools)
        self.runtime = runtime
        self.allowed = allowed
        self._approvals = approvals
        self._on_event = on_event

    def can_use(self, name: str) -> bool:
        return name in self.allowed and name in self._tools

    async def invoke[I: BaseModel, O: BaseModel](self, tool_cls: type[Tool[I, O]], inp: I) -> O:
        """Typed call: ``await ctx.invoke(ProfileTool, ProfileInput(...))``."""
        result = await self.call(tool_cls.name, inp)
        if not isinstance(result, tool_cls.output_model):  # pragma: no cover - checked in call
            raise ToolError("invalid_output", f"{tool_cls.name} returned an unexpected result")
        return result

    async def call(self, name: str, payload: BaseModel | Mapping[str, Any]) -> BaseModel:
        started = time.monotonic()
        tool = self._tools.get(name)
        if tool is None or name not in self.allowed:
            await self._emit(name, "denied", started, {}, error=ToolNotAllowedError(name))
            raise ToolNotAllowedError(name)
        try:
            inp = tool.input_model.model_validate(
                payload.model_dump() if isinstance(payload, BaseModel) else payload
            )
        except ValidationError as exc:
            error = ToolError("invalid_input", _errors(exc))
            await self._emit(name, "error", started, {}, error=error)
            raise error from exc
        summary = tool.summarize(inp)
        digest = params_hash(name, inp)
        if tool.requires_approval:
            try:
                approved = self._approvals is not None and await self._approvals.is_approved(
                    name, digest
                )
            except ToolError as denied:  # the owner said no to this exact call
                await self._emit(name, "denied", started, summary, digest=digest, error=denied)
                raise
            if not approved:
                await self._emit(name, "approval_required", started, summary, digest=digest)
                raise ApprovalRequiredError(name, digest, summary)
        try:
            async with asyncio.timeout(tool.timeout_s):
                result = await tool.run(inp, self.runtime)
        except TimeoutError:
            error = ToolError(
                "timeout", f"{name} took longer than {tool.timeout_s}s", retryable=True
            )
            await self._emit(name, "error", started, summary, digest=digest, error=error)
            raise error from None
        except ToolError as exc:
            await self._emit(name, "error", started, summary, digest=digest, error=exc)
            raise
        except Exception as exc:
            # Unexpected bug or library error: log the type only (messages may echo data).
            error = ToolError("tool_failed", f"{name} failed ({type(exc).__name__})")
            await self._emit(name, "error", started, summary, digest=digest, error=error)
            raise error from exc
        if not isinstance(result, tool.output_model):
            error = ToolError("invalid_output", f"{name} returned an unexpected result")
            await self._emit(name, "error", started, summary, digest=digest, error=error)
            raise error
        await self._emit(name, "ok", started, summary, digest=digest)
        output: BaseModel = result
        return output

    async def _emit(
        self,
        tool: str,
        status: str,
        started: float,
        summary: dict[str, Any],
        *,
        digest: str | None = None,
        error: ToolError | None = None,
    ) -> None:
        if self._on_event is None:
            return
        await self._on_event(
            ToolCallEvent(
                tool=tool,
                status=status,
                duration_ms=int((time.monotonic() - started) * 1000),
                input_summary=summary,
                params_hash=digest,
                error_code=error.code if error else None,
                error_message=error.message if error else None,
            )
        )


def _errors(exc: ValidationError) -> str:
    return "; ".join(
        f"{'.'.join(str(p) for p in e['loc']) or '(input)'}: {e['msg']}" for e in exc.errors()[:10]
    )
