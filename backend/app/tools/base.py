"""Tool base class, runtime services and typed errors.

A tool is a typed function with a declared risk. Agents never call one directly: they go
through ``ToolContext``, which enforces the node's allow-list and approval policy.
"""

from __future__ import annotations

import uuid
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, ClassVar

import httpx
from pydantic import BaseModel

from app.core.config import Settings
from app.core.states import ToolRisk
from app.db.session import Database
from app.security.url_guard import Resolver
from app.storage.base import ObjectStore

MAX_LOGGED_STRING = 200


class ToolError(Exception):
    """A tool failed. ``retryable`` tells the executor whether another attempt may help."""

    def __init__(self, code: str, message: str, *, retryable: bool = False) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.retryable = retryable


class ToolNotAllowedError(ToolError):
    def __init__(self, tool: str) -> None:
        super().__init__("tool_not_allowed", f"Tool {tool!r} is not allowed for this step.")
        self.tool = tool


class ApprovalRequiredError(Exception):
    """The exact call needs a user's approval first. The node is suspended, not failed."""

    def __init__(self, tool: str, params_hash: str, summary: dict[str, Any]) -> None:
        super().__init__(f"Approval required for {tool}")
        self.tool = tool
        self.params_hash = params_hash
        self.summary = summary


@dataclass
class ToolRuntime:
    """Per-node services handed to tools. Built by the executor, never by an agent."""

    owner_id: uuid.UUID
    task_id: uuid.UUID
    db: Database
    store: ObjectStore
    settings: Settings
    scratch: Path
    allowed_file_ids: frozenset[uuid.UUID] = field(default_factory=frozenset)
    workflow_id: uuid.UUID | None = None
    node_id: uuid.UUID | None = None
    # Tests inject a transport to stand in for the sandbox-runner service.
    sandbox_transport: httpx.AsyncBaseTransport | None = None
    # ...and for web search, page fetches and DNS (None = the real network).
    search_transport: httpx.AsyncBaseTransport | None = None
    web_transport: httpx.AsyncBaseTransport | None = None
    web_resolver: Resolver | None = None


class Tool[In: BaseModel, Out: BaseModel](ABC):
    name: ClassVar[str]
    description: ClassVar[str]
    risk: ClassVar[ToolRisk]
    requires_approval: ClassVar[bool] = False
    timeout_s: ClassVar[int] = 120
    input_model: type[In]
    output_model: type[Out]

    @abstractmethod
    async def run(self, inp: In, rt: ToolRuntime) -> Out: ...

    def summarize(self, inp: In) -> dict[str, Any]:
        """What's logged and shown on an approval card. Long strings are cut."""
        summary: dict[str, Any] = _truncate(inp.model_dump(mode="json"))
        return summary


def _truncate(value: Any) -> Any:
    if isinstance(value, str):
        return value if len(value) <= MAX_LOGGED_STRING else value[:MAX_LOGGED_STRING] + "…"
    if isinstance(value, dict):
        return {k: _truncate(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_truncate(v) for v in value[:50]]
    return value
