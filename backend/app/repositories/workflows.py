"""Workflow engine persistence: leases on planning workflows and ready nodes, graph reads.

Claims use ``FOR UPDATE SKIP LOCKED`` so any number of workers can poll the same tables
without taking the same work twice. Lock order everywhere: workflow, then task, then nodes.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta

from sqlalchemy import and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.states import ApprovalStatus, NodeStatus, WorkflowStatus
from app.models import (
    AgentOutput,
    ApprovalDecision,
    ApprovalRequest,
    Workflow,
    WorkflowEdge,
    WorkflowEvent,
    WorkflowNode,
)


class WorkflowRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def claim_planning(
        self, worker_id: str, now: datetime, lease: timedelta
    ) -> Workflow | None:
        stmt = (
            select(Workflow)
            .where(
                Workflow.status == WorkflowStatus.PLANNING,
                Workflow.cancel_requested_at.is_(None),
                or_(Workflow.lease_expires_at.is_(None), Workflow.lease_expires_at < now),
            )
            .order_by(Workflow.created_at)
            .limit(1)
            .with_for_update(skip_locked=True)
        )
        workflow = (await self.session.execute(stmt)).scalar_one_or_none()
        if workflow is not None:
            workflow.lease_owner = worker_id
            workflow.lease_expires_at = now + lease
        return workflow

    async def claim_ready_node(
        self, worker_id: str, now: datetime, lease: timedelta
    ) -> tuple[Workflow, WorkflowNode] | None:
        """Lease one due READY node. The workflow is locked first (lock order), then a node of
        it is taken with SKIP LOCKED, so several workers can claim steps of one workflow."""
        active = (WorkflowStatus.RUNNING, WorkflowStatus.VERIFYING, WorkflowStatus.REPORTING)
        due = and_(
            WorkflowNode.status == NodeStatus.READY,
            or_(WorkflowNode.next_run_at.is_(None), WorkflowNode.next_run_at <= now),
        )
        candidates = (
            select(WorkflowNode.workflow_id)
            .join(Workflow, Workflow.id == WorkflowNode.workflow_id)
            .where(due, Workflow.status.in_(active), Workflow.cancel_requested_at.is_(None))
            .order_by(WorkflowNode.next_run_at.nulls_first(), WorkflowNode.created_at)
            .limit(5)
        )
        for workflow_id in dict.fromkeys((await self.session.execute(candidates)).scalars()):
            workflow = await self.get(workflow_id, lock=True)
            if (
                workflow is None
                or workflow.status not in active
                or workflow.cancel_requested_at is not None
            ):
                continue
            stmt = (
                select(WorkflowNode)
                .where(WorkflowNode.workflow_id == workflow_id, due)
                .order_by(WorkflowNode.next_run_at.nulls_first(), WorkflowNode.created_at)
                .limit(1)
                .with_for_update(skip_locked=True)
            )
            node = (await self.session.execute(stmt)).scalar_one_or_none()
            if node is not None:
                node.lease_owner = worker_id
                node.lease_expires_at = now + lease
                return workflow, node
        return None

    async def expired_node_ids(self, now: datetime, limit: int = 20) -> list[uuid.UUID]:
        stmt = (
            select(WorkflowNode.id)
            .where(WorkflowNode.status == NodeStatus.RUNNING, WorkflowNode.lease_expires_at < now)
            .limit(limit)
        )
        return list((await self.session.execute(stmt)).scalars())

    async def lock_node(self, node_id: uuid.UUID) -> WorkflowNode | None:
        stmt = select(WorkflowNode).where(WorkflowNode.id == node_id).with_for_update()
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def cancelling(self, limit: int = 20) -> list[Workflow]:
        stmt = (
            select(Workflow)
            .where(
                Workflow.cancel_requested_at.is_not(None),
                Workflow.status.not_in(
                    (WorkflowStatus.COMPLETED, WorkflowStatus.FAILED, WorkflowStatus.CANCELLED)
                ),
            )
            .limit(limit)
            .with_for_update(skip_locked=True)
        )
        return list((await self.session.execute(stmt)).scalars())

    async def get(self, workflow_id: uuid.UUID, *, lock: bool = False) -> Workflow | None:
        stmt = select(Workflow).where(Workflow.id == workflow_id)
        if lock:
            stmt = stmt.with_for_update()
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def nodes(self, workflow_id: uuid.UUID, *, lock: bool = False) -> list[WorkflowNode]:
        stmt = (
            select(WorkflowNode)
            .where(WorkflowNode.workflow_id == workflow_id)
            .order_by(WorkflowNode.created_at, WorkflowNode.key)
        )
        if lock:
            stmt = stmt.with_for_update()
        return list((await self.session.execute(stmt)).scalars())

    async def edges(self, workflow_id: uuid.UUID) -> list[WorkflowEdge]:
        stmt = select(WorkflowEdge).where(WorkflowEdge.workflow_id == workflow_id)
        return list((await self.session.execute(stmt)).scalars())

    async def outputs(self, output_ids: list[uuid.UUID]) -> dict[uuid.UUID, AgentOutput]:
        if not output_ids:
            return {}
        stmt = select(AgentOutput).where(AgentOutput.id.in_(output_ids))
        return {o.id: o for o in (await self.session.execute(stmt)).scalars()}

    async def approval_for(self, node_id: uuid.UUID, params_hash: str) -> ApprovalRequest | None:
        stmt = (
            select(ApprovalRequest)
            .where(
                and_(
                    ApprovalRequest.node_id == node_id,
                    ApprovalRequest.params_hash == params_hash,
                )
            )
            .order_by(ApprovalRequest.created_at.desc())
            .limit(1)
        )
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def events_after(
        self, workflow_id: uuid.UUID, after_id: int, limit: int = 200
    ) -> list[WorkflowEvent]:
        stmt = (
            select(WorkflowEvent)
            .where(WorkflowEvent.workflow_id == workflow_id, WorkflowEvent.id > after_id)
            .order_by(WorkflowEvent.id)
            .limit(limit)
        )
        return list((await self.session.execute(stmt)).scalars())

    async def decisions_to_apply(
        self, now: datetime, limit: int = 20
    ) -> list[tuple[uuid.UUID, uuid.UUID]]:
        """(approval id, workflow id) of decided-but-unapplied or expired approvals."""
        stmt = (
            select(ApprovalRequest.id, ApprovalRequest.workflow_id)
            .where(
                ApprovalRequest.applied_at.is_(None),
                or_(
                    ApprovalRequest.status != ApprovalStatus.PENDING,
                    ApprovalRequest.expires_at < now,
                ),
            )
            .order_by(ApprovalRequest.created_at)
            .limit(limit)
        )
        return [(a, w) for a, w in (await self.session.execute(stmt)).all()]

    async def lock_approval(self, approval_id: uuid.UUID) -> ApprovalRequest | None:
        stmt = select(ApprovalRequest).where(ApprovalRequest.id == approval_id).with_for_update()
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def pending_approvals(
        self, workflow_id: uuid.UUID, *, node_id: uuid.UUID | None = None
    ) -> list[ApprovalRequest]:
        stmt = select(ApprovalRequest).where(
            ApprovalRequest.workflow_id == workflow_id,
            ApprovalRequest.status == ApprovalStatus.PENDING,
        )
        if node_id is not None:
            stmt = stmt.where(ApprovalRequest.node_id == node_id)
        return list((await self.session.execute(stmt)).scalars())

    async def decision_comment(self, approval_id: uuid.UUID) -> str | None:
        stmt = (
            select(ApprovalDecision.comment)
            .where(ApprovalDecision.request_id == approval_id)
            .order_by(ApprovalDecision.created_at.desc())
            .limit(1)
        )
        return (await self.session.execute(stmt)).scalar_one_or_none()
