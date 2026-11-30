"""Workflow engine persistence: workflows, nodes, edges, executions, outputs, handoffs,
tool calls, logs and the event stream (SSE replay + outbox)."""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    ForeignKey,
    Identity,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.states import (
    AgentRole,
    AttemptStatus,
    LogLevel,
    NodeStatus,
    ToolRisk,
    WorkflowStatus,
)
from app.db.base import Base, CreatedAtMixin, IdMixin, TimestampMixin, pg_enum, tstz

_ACTIVE_WORKFLOW = "status NOT IN ('COMPLETED', 'FAILED', 'CANCELLED')"


class AgentDefinition(IdMixin, TimestampMixin, Base):
    """Catalogue entry, seeded from code at startup; read-only through the API."""

    __tablename__ = "agent_definitions"
    __table_args__ = (UniqueConstraint("role", "version"),)

    role: Mapped[AgentRole] = mapped_column(pg_enum(AgentRole, "agent_role"), nullable=False)
    version: Mapped[str] = mapped_column(String(32), nullable=False)
    display_name: Mapped[str] = mapped_column(String(100), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    input_schema: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    output_schema: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    allowed_tools: Mapped[list[str]] = mapped_column(ARRAY(String(64)), nullable=False)
    is_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)


class Workflow(IdMixin, TimestampMixin, Base):
    __tablename__ = "workflows"
    __table_args__ = (
        UniqueConstraint("task_id", "version_no"),
        Index("ix_workflows_owner_id_created_at", "owner_id", "created_at"),
        Index("ix_workflows_active_status", "status", postgresql_where=text(_ACTIVE_WORKFLOW)),
        CheckConstraint("repair_rounds >= 0", name="repair_rounds_non_negative"),
    )

    task_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tasks.id"), nullable=False)
    owner_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"), nullable=False)
    version_no: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[WorkflowStatus] = mapped_column(
        pg_enum(WorkflowStatus, "workflow_status"),
        nullable=False,
        default=WorkflowStatus.PLANNING,
    )
    plan: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    plan_rationale: Mapped[str | None] = mapped_column(Text)
    replan_of_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("workflows.id"))
    repair_rounds: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    budget: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    usage_tokens: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    usage_cost_usd: Mapped[Decimal] = mapped_column(
        Numeric(12, 6), nullable=False, default=Decimal(0)
    )
    cancel_requested_at: Mapped[datetime | None] = mapped_column(tstz())
    started_at: Mapped[datetime | None] = mapped_column(tstz())
    finished_at: Mapped[datetime | None] = mapped_column(tstz())
    failure_reason: Mapped[str | None] = mapped_column(Text)
    lease_owner: Mapped[str | None] = mapped_column(String(128))
    lease_expires_at: Mapped[datetime | None] = mapped_column(tstz())
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)


class WorkflowNode(IdMixin, TimestampMixin, Base):
    __tablename__ = "workflow_nodes"
    __table_args__ = (
        UniqueConstraint("workflow_id", "key"),
        Index("ix_workflow_nodes_ready", "next_run_at", postgresql_where=text("status = 'READY'")),
        Index(
            "ix_workflow_nodes_running_lease",
            "lease_expires_at",
            postgresql_where=text("status = 'RUNNING'"),
        ),
        CheckConstraint("attempts >= 0 AND attempts <= max_attempts", name="attempts_bounded"),
    )

    workflow_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workflows.id"), nullable=False, index=True
    )
    key: Mapped[str] = mapped_column(String(64), nullable=False)
    agent_role: Mapped[AgentRole] = mapped_column(pg_enum(AgentRole, "agent_role"), nullable=False)
    objective: Mapped[str] = mapped_column(Text, nullable=False)
    input_bindings: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, nullable=False, default=list
    )
    tools: Mapped[list[str]] = mapped_column(ARRAY(String(64)), nullable=False, default=list)
    condition: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    retry_policy: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    timeout_s: Mapped[int] = mapped_column(Integer, nullable=False)
    is_system: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    status: Mapped[NodeStatus] = mapped_column(
        pg_enum(NodeStatus, "node_status"), nullable=False, default=NodeStatus.PENDING
    )
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    max_attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=3)
    next_run_at: Mapped[datetime | None] = mapped_column(tstz())
    lease_owner: Mapped[str | None] = mapped_column(String(128))
    lease_expires_at: Mapped[datetime | None] = mapped_column(tstz())
    output_id: Mapped[uuid.UUID | None] = mapped_column()  # -> agent_outputs.id (set by service)
    superseded_by_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("workflow_nodes.id"))
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)


class WorkflowEdge(Base):
    __tablename__ = "workflow_edges"
    __table_args__ = (CheckConstraint("from_node_id <> to_node_id", name="no_self_loop"),)

    workflow_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workflows.id"), nullable=False, index=True
    )
    from_node_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workflow_nodes.id"), primary_key=True
    )
    to_node_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workflow_nodes.id"), primary_key=True, index=True
    )


class AgentExecution(IdMixin, CreatedAtMixin, Base):
    """One attempt at running a node. Never updated after it reaches a final status."""

    __tablename__ = "agent_executions"
    __table_args__ = (UniqueConstraint("node_id", "attempt_no"),)

    node_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workflow_nodes.id"), nullable=False, index=True
    )
    attempt_no: Mapped[int] = mapped_column(Integer, nullable=False)
    agent_role: Mapped[AgentRole] = mapped_column(pg_enum(AgentRole, "agent_role"), nullable=False)
    agent_version: Mapped[str] = mapped_column(String(32), nullable=False)
    status: Mapped[AttemptStatus] = mapped_column(
        pg_enum(AttemptStatus, "attempt_status"), nullable=False
    )
    input: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    error_kind: Mapped[str | None] = mapped_column(String(64))
    error_message: Mapped[str | None] = mapped_column(Text)
    retryable: Mapped[bool | None] = mapped_column(Boolean)
    worker_id: Mapped[str | None] = mapped_column(String(128))
    started_at: Mapped[datetime] = mapped_column(tstz(), nullable=False)
    finished_at: Mapped[datetime | None] = mapped_column(tstz())
    duration_ms: Mapped[int | None] = mapped_column(Integer)


class AgentOutput(IdMixin, CreatedAtMixin, Base):
    __tablename__ = "agent_outputs"

    execution_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("agent_executions.id"), unique=True, nullable=False
    )
    node_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workflow_nodes.id"), nullable=False, index=True
    )
    output_type: Mapped[str] = mapped_column(String(64), nullable=False)
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    summary: Mapped[str] = mapped_column(Text, nullable=False)


class Handoff(IdMixin, CreatedAtMixin, Base):
    """Exactly what each agent attempt received from which upstream output."""

    __tablename__ = "handoffs"

    workflow_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workflows.id"), nullable=False)
    from_node_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workflow_nodes.id"), nullable=False)
    to_node_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workflow_nodes.id"), nullable=False)
    to_execution_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("agent_executions.id"), nullable=False, index=True
    )
    from_output_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("agent_outputs.id"), nullable=False
    )
    binding: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)


class ToolCall(IdMixin, CreatedAtMixin, Base):
    __tablename__ = "tool_calls"

    execution_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("agent_executions.id"), nullable=False, index=True
    )
    tool_name: Mapped[str] = mapped_column(String(64), nullable=False)
    risk: Mapped[ToolRisk] = mapped_column(pg_enum(ToolRisk, "tool_risk"), nullable=False)
    input_redacted: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    params_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    output_summary: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    error_message: Mapped[str | None] = mapped_column(Text)
    approval_request_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("approval_requests.id")
    )
    duration_ms: Mapped[int | None] = mapped_column(Integer)


class ExecutionLog(CreatedAtMixin, Base):
    __tablename__ = "execution_logs"
    __table_args__ = (Index("ix_execution_logs_workflow_id_id", "workflow_id", "id"),)

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    workflow_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workflows.id"), nullable=False)
    node_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("workflow_nodes.id"))
    execution_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("agent_executions.id"))
    level: Mapped[LogLevel] = mapped_column(pg_enum(LogLevel, "log_level"), nullable=False)
    message: Mapped[str] = mapped_column(Text, nullable=False)
    data: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    request_id: Mapped[str | None] = mapped_column(String(128))


class WorkflowEvent(CreatedAtMixin, Base):
    """Ordered event stream per workflow. ``id`` is the SSE event id (Last-Event-ID replay)."""

    __tablename__ = "workflow_events"
    __table_args__ = (Index("ix_workflow_events_workflow_id_id", "workflow_id", "id"),)

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    workflow_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workflows.id"), nullable=False)
    owner_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"), nullable=False)
    type: Mapped[str] = mapped_column(String(64), nullable=False)
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
