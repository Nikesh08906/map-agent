"""ToolContext policy: allow-list, validation, approval by exact-input hash, timeout, events."""

from __future__ import annotations

import asyncio
import uuid
from pathlib import Path
from typing import Any, ClassVar

import pytest
from pydantic import BaseModel

from app.core.config import Environment, Settings
from app.core.states import ToolRisk
from app.tools.base import ApprovalRequiredError, Tool, ToolError, ToolRuntime
from app.tools.context import ToolCallEvent, ToolContext, params_hash
from app.tools.registry import TOOL_CLASSES, build_tools


class EchoIn(BaseModel):
    text: str
    delay: float = 0


class EchoOut(BaseModel):
    text: str


class Echo(Tool[EchoIn, EchoOut]):
    name: ClassVar[str] = "test.echo"
    description: ClassVar[str] = "echo"
    risk: ClassVar[ToolRisk] = ToolRisk.READ_ONLY
    timeout_s: ClassVar[int] = 1
    input_model = EchoIn
    output_model = EchoOut

    async def run(self, inp: EchoIn, rt: ToolRuntime) -> EchoOut:
        await asyncio.sleep(inp.delay)
        return EchoOut(text=inp.text)


class Send(Echo):
    name: ClassVar[str] = "test.send"
    risk: ClassVar[ToolRisk] = ToolRisk.EXTERNAL_WRITE
    requires_approval: ClassVar[bool] = True


class Broken(Echo):
    name: ClassVar[str] = "test.broken"

    async def run(self, inp: EchoIn, rt: ToolRuntime) -> EchoOut:
        raise RuntimeError("secret data in message")


class Grants:
    def __init__(self, *approved: str) -> None:
        self.approved = set(approved)

    async def is_approved(self, tool: str, params_hash: str) -> bool:
        return params_hash in self.approved


def _ctx(approvals: Any = None) -> tuple[ToolContext, list[ToolCallEvent]]:
    events: list[ToolCallEvent] = []

    async def sink(e: ToolCallEvent) -> None:
        events.append(e)

    runtime = ToolRuntime(
        owner_id=uuid.uuid4(),
        task_id=uuid.uuid4(),
        db=None,  # type: ignore[arg-type]
        store=None,  # type: ignore[arg-type]
        settings=Settings(environment=Environment.TEST, _env_file=None),  # type: ignore[call-arg]
        scratch=Path("/nonexistent"),
    )
    tools = {t.name: t() for t in (Echo, Send, Broken)}
    ctx = ToolContext(tools, runtime, allowed=frozenset(tools), approvals=approvals, on_event=sink)
    return ctx, events


async def test_successful_call_logs_truncated_summary() -> None:
    ctx, events = _ctx()
    out = await ctx.invoke(Echo, EchoIn(text="x" * 500))
    assert out.text == "x" * 500
    assert events[0].status == "ok"
    assert len(events[0].input_summary["text"]) == 201


async def test_invalid_input_is_rejected_before_running() -> None:
    ctx, events = _ctx()
    with pytest.raises(ToolError) as info:
        await ctx.call("test.echo", {"text": 5, "extra": True})
    assert info.value.code == "invalid_input"
    assert events[0].status == "error"


async def test_approval_needed_for_exact_input() -> None:
    ctx, events = _ctx(Grants())
    with pytest.raises(ApprovalRequiredError) as info:
        await ctx.call("test.send", {"text": "hello"})
    digest = info.value.params_hash
    assert digest == params_hash("test.send", EchoIn(text="hello"))
    assert info.value.summary == {"text": "hello", "delay": 0}
    assert events[0].status == "approval_required"

    approved, _ = _ctx(Grants(digest))
    assert (await approved.call("test.send", {"text": "hello"})).text == "hello"  # type: ignore[attr-defined]
    # Changing any parameter needs a new approval.
    with pytest.raises(ApprovalRequiredError):
        await approved.call("test.send", {"text": "hello!"})


async def test_no_approval_checker_means_never_approved() -> None:
    ctx, _ = _ctx(None)
    with pytest.raises(ApprovalRequiredError):
        await ctx.call("test.send", {"text": "hello"})


async def test_timeout_is_retryable() -> None:
    ctx, events = _ctx()
    with pytest.raises(ToolError) as info:
        await ctx.call("test.echo", {"text": "slow", "delay": 3})
    assert info.value.code == "timeout"
    assert info.value.retryable
    assert events[-1].error_code == "timeout"


async def test_unexpected_errors_are_wrapped_without_message() -> None:
    ctx, events = _ctx()
    with pytest.raises(ToolError) as info:
        await ctx.call("test.broken", {"text": "x"})
    assert info.value.code == "tool_failed"
    assert "secret" not in info.value.message
    assert "secret" not in (events[-1].error_message or "")


def test_registry_names_are_unique_and_declared() -> None:
    tools = build_tools()
    assert len(tools) == len(TOOL_CLASSES)
    for tool in tools.values():
        assert tool.name and tool.description
        assert isinstance(tool.risk, ToolRisk)
        assert tool.requires_approval == (
            tool.risk in (ToolRisk.CODE_EXECUTION, ToolRisk.EXTERNAL_READ)
        )
