from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel

from app.core.states import AgentRole, NodeStatus, WorkflowStatus


class NodeOut(BaseModel):
    id: uuid.UUID
    key: str
    role: AgentRole
    objective: str
    status: NodeStatus
    depends_on: list[str]
    is_system: bool
    attempts: int
    max_attempts: int
    condition: dict[str, Any] | None
    # Replaced by a repair round; its output is kept for the record.
    superseded: bool
    repair_round: int
    updated_at: datetime


class WorkflowOut(BaseModel):
    id: uuid.UUID
    task_id: uuid.UUID
    version_no: int
    status: WorkflowStatus
    domain: str | None
    rationale: str | None
    criteria: list[str]
    nodes: list[NodeOut]
    repair_rounds: int
    cancel_requested: bool
    failure_reason: str | None
    usage_tokens: int
    started_at: datetime | None
    finished_at: datetime | None
    created_at: datetime


class EventOut(BaseModel):
    id: int
    type: str
    payload: dict[str, Any]
    created_at: datetime


class EventPage(BaseModel):
    items: list[EventOut]
    # Pass as ``after`` to continue; equal to the request's ``after`` when nothing is new.
    last_id: int
    finished: bool
