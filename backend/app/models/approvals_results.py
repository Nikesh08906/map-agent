"""Approvals, verification reports, results and artifacts."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    text,
)
from sqlalchemy.dialects.postgresql import INET, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.states import (
    ApprovalDecisionKind,
    ApprovalKind,
    ApprovalStatus,
    ArtifactKind,
    ExportStatus,
    RiskLevel,
    VerificationStatus,
)
from app.db.base import Base, CreatedAtMixin, IdMixin, TimestampMixin, pg_enum, tstz


class ApprovalRequest(IdMixin, TimestampMixin, Base):
    __tablename__ = "approval_requests"
    __table_args__ = (
        Index("ix_approval_requests_owner_id_status", "owner_id", "status"),
        # Never two open requests for the same exact action on the same node.
        Index(
            "uq_approval_requests_pending_action",
            "node_id",
            "params_hash",
            unique=True,
            postgresql_where=text("status = 'PENDING'"),
        ),
        Index(
            "ix_approval_requests_unapplied",
            "created_at",
            postgresql_where=text("applied_at IS NULL"),
        ),
    )

    owner_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"), nullable=False)
    task_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tasks.id"), nullable=False)
    workflow_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workflows.id"), nullable=False)
    node_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("workflow_nodes.id"))
    kind: Mapped[ApprovalKind] = mapped_column(
        pg_enum(ApprovalKind, "approval_kind"), nullable=False
    )
    tool_name: Mapped[str | None] = mapped_column(String(64))
    action_summary: Mapped[str] = mapped_column(Text, nullable=False)
    params_redacted: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    params_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    risk_level: Mapped[RiskLevel] = mapped_column(pg_enum(RiskLevel, "risk_level"), nullable=False)
    risk_description: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[ApprovalStatus] = mapped_column(
        pg_enum(ApprovalStatus, "approval_status"),
        nullable=False,
        default=ApprovalStatus.PENDING,
    )
    expires_at: Mapped[datetime] = mapped_column(tstz(), nullable=False)
    # Set by the engine once it has acted on the decision (started the plan, resumed or
    # denied the step), so each decision is applied exactly once.
    applied_at: Mapped[datetime | None] = mapped_column(tstz())


class ApprovalDecision(IdMixin, CreatedAtMixin, Base):
    """Immutable record of a human decision. Only the task owner can create one."""

    __tablename__ = "approval_decisions"

    request_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("approval_requests.id"), unique=True, nullable=False
    )
    decided_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"), nullable=False)
    decision: Mapped[ApprovalDecisionKind] = mapped_column(
        pg_enum(ApprovalDecisionKind, "approval_decision_kind"), nullable=False
    )
    comment: Mapped[str | None] = mapped_column(Text)
    ip: Mapped[str | None] = mapped_column(INET)
    user_agent: Mapped[str | None] = mapped_column(String(512))


class VerificationReport(IdMixin, CreatedAtMixin, Base):
    __tablename__ = "verification_reports"
    __table_args__ = (
        Index("ix_verification_reports_workflow_id_created_at", "workflow_id", "created_at"),
    )

    workflow_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workflows.id"), nullable=False)
    node_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workflow_nodes.id"), nullable=False)
    execution_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("agent_executions.id"), nullable=False
    )
    status: Mapped[VerificationStatus] = mapped_column(
        pg_enum(VerificationStatus, "verification_status"), nullable=False
    )
    round_no: Mapped[int] = mapped_column(Integer, nullable=False)
    checks: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, nullable=False)
    issues: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, nullable=False)
    retry_recommendation: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    limitations: Mapped[list[str]] = mapped_column(JSONB, nullable=False, default=list)


class Result(IdMixin, TimestampMixin, Base):
    __tablename__ = "results"
    __table_args__ = (
        Index("ix_results_owner_id_created_at", "owner_id", "created_at"),
        # Spec §13: nothing is delivered unless mandatory verification passed.
        CheckConstraint(
            "NOT delivered OR verification_status = 'PASS'", name="delivered_requires_pass"
        ),
    )

    owner_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"), nullable=False)
    task_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tasks.id"), nullable=False, index=True)
    workflow_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workflows.id"), unique=True, nullable=False
    )
    verification_report_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("verification_reports.id")
    )
    verification_status: Mapped[VerificationStatus | None] = mapped_column(
        pg_enum(VerificationStatus, "verification_status")
    )
    summary: Mapped[str] = mapped_column(Text, nullable=False)
    report: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    delivered: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)


class Artifact(IdMixin, CreatedAtMixin, Base):
    __tablename__ = "artifacts"
    __table_args__ = (
        Index("ix_artifacts_owner_id_task_id", "owner_id", "task_id"),
        CheckConstraint("size_bytes >= 0", name="size_non_negative"),
    )

    owner_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"), nullable=False)
    task_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tasks.id"), nullable=False)
    workflow_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workflows.id"), nullable=False)
    node_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("workflow_nodes.id"))
    result_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("results.id"), index=True)
    kind: Mapped[ArtifactKind] = mapped_column(
        pg_enum(ArtifactKind, "artifact_kind"), nullable=False
    )
    storage_key: Mapped[str] = mapped_column(String(255), unique=True, nullable=False)
    filename: Mapped[str] = mapped_column(String(255), nullable=False)
    content_type: Mapped[str] = mapped_column(String(127), nullable=False)
    size_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    expires_at: Mapped[datetime | None] = mapped_column(tstz())


class Export(IdMixin, TimestampMixin, Base):
    """A durable job that renders a result into a file format (PDF, DOCX, CSV, JSON).

    Created at delivery for the task's chosen formats, or on demand. Workers claim pending
    jobs with a lease; finished jobs list the artifacts they produced.
    """

    __tablename__ = "exports"
    __table_args__ = (
        CheckConstraint("format IN ('pdf', 'docx', 'csv', 'json')", name="format_known"),
        Index("ix_exports_result_id", "result_id"),
        Index(
            "ix_exports_queue",
            "created_at",
            postgresql_where=text("status IN ('PENDING', 'RUNNING')"),
        ),
    )

    owner_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"), nullable=False)
    task_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tasks.id"), nullable=False)
    result_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("results.id"), nullable=False)
    format: Mapped[str] = mapped_column(String(8), nullable=False)
    status: Mapped[ExportStatus] = mapped_column(
        pg_enum(ExportStatus, "export_status"), nullable=False, default=ExportStatus.PENDING
    )
    on_demand: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    artifact_ids: Mapped[list[str]] = mapped_column(JSONB, nullable=False, default=list)
    error: Mapped[str | None] = mapped_column(Text)
    lease_owner: Mapped[str | None] = mapped_column(String(128))
    lease_expires_at: Mapped[datetime | None] = mapped_column(tstz())
    finished_at: Mapped[datetime | None] = mapped_column(tstz())
