from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field

from app.core.states import ApprovalDecisionKind, ApprovalKind, ApprovalStatus, RiskLevel


class DecisionIn(BaseModel):
    decision: ApprovalDecisionKind
    comment: str | None = Field(default=None, max_length=2000)


class DecisionOut(BaseModel):
    decision: ApprovalDecisionKind
    comment: str | None
    decided_at: datetime


class ApprovalOut(BaseModel):
    id: uuid.UUID
    task_id: uuid.UUID
    workflow_id: uuid.UUID
    node_id: uuid.UUID | None
    kind: ApprovalKind
    tool_name: str | None
    action_summary: str
    # The exact action, as shown to the person. Secrets are never part of tool inputs.
    params: dict[str, Any]
    params_hash: str
    risk_level: RiskLevel
    risk_description: str
    status: ApprovalStatus
    expires_at: datetime
    created_at: datetime
    decision: DecisionOut | None
