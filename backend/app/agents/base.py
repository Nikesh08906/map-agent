"""Agent base class and the context the executor hands to each run.

Agents receive everything through ``AgentContext``: tools (permission-checked), the LLM
client (budget-aware), a log, and a cancellation token. They never touch the database,
environment or secrets.
"""

from __future__ import annotations

import asyncio
import uuid
from abc import ABC, abstractmethod
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any, ClassVar

from pydantic import BaseModel

from app.agents.contracts import AgentOutputBase
from app.core.states import AgentRole, LogLevel
from app.providers.client import LLMClient
from app.tools.context import ToolContext


class AgentInputError(Exception):
    """The input can't be worked on (not retryable)."""


class CancelledError(Exception):
    """The workflow was cancelled while this agent was running."""


class CancellationToken:
    def __init__(self) -> None:
        self._event = asyncio.Event()

    def cancel(self) -> None:
        self._event.set()

    @property
    def cancelled(self) -> bool:
        return self._event.is_set()

    def check(self) -> None:
        if self._event.is_set():
            raise CancelledError("cancelled")


LogSink = Callable[[LogLevel, str, dict[str, Any]], Awaitable[None]]


async def _discard(level: LogLevel, message: str, data: dict[str, Any]) -> None:
    return None


@dataclass
class AgentContext:
    owner_id: uuid.UUID
    task_id: uuid.UUID
    tools: ToolContext
    llm: LLMClient
    workflow_id: uuid.UUID | None = None
    node_id: uuid.UUID | None = None
    attempt_no: int = 1
    cancel: CancellationToken = field(default_factory=CancellationToken)
    log_sink: LogSink = _discard

    async def log(self, message: str, level: LogLevel = LogLevel.INFO, **data: Any) -> None:
        await self.log_sink(level, message, data)


class Agent[In: BaseModel, Out: AgentOutputBase](ABC):
    role: ClassVar[AgentRole]
    name: ClassVar[str]
    description: ClassVar[str]
    version: ClassVar[str]  # bump when prompts or logic change; stored per execution
    allowed_tools: ClassVar[frozenset[str]]
    default_timeout_s: ClassVar[int] = 600
    input_model: type[In]
    output_model: type[Out]

    @abstractmethod
    async def run(self, inp: In, ctx: AgentContext) -> Out: ...
