"""Approval requests for the signed-in user, and recording their decisions.

A decision is an immutable ``approval_decisions`` row plus the request's new status, written
in one transaction with an ``approval.decided`` event and an audit entry. The workflow engine
then applies it (starts the plan, or runs the waiting step again), so every state change of
a workflow still happens in one place.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import utcnow
from app.core.errors import ConflictError, NotFoundError
from app.core.ids import uuid7
from app.core.states import (
    TERMINAL_WORKFLOW_STATES,
    ApprovalDecisionKind,
    ApprovalStatus,
)
from app.models import ApprovalDecision, ApprovalRequest, Workflow, WorkflowEvent
from app.repositories.approvals import ApprovalRepository
from app.repositories.audit import AuditRepository, RequestMeta
from app.schemas.approvals import DecisionIn


@dataclass(frozen=True, slots=True)
class ApprovalView:
    request: ApprovalRequest
    decision: ApprovalDecision | None


class ApprovalService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.repo = ApprovalRepository(session)

    async def _view(self, request: ApprovalRequest) -> ApprovalView:
        decisions = await self.repo.decisions(request.id)
        return ApprovalView(request, decisions[-1] if decisions else None)

    async def get(self, owner_id: uuid.UUID, approval_id: uuid.UUID) -> ApprovalView:
        request = await self.repo.get_owned(owner_id, approval_id)
        if request is None:
            raise NotFoundError("Approval request not found.")
        return await self._view(request)

    async def list(
        self,
        owner_id: uuid.UUID,
        *,
        limit: int,
        cursor: str | None,
        status: ApprovalStatus | None,
        task_id: uuid.UUID | None,
    ) -> list[ApprovalView]:
        rows = await self.repo.list_owned(
            owner_id, limit=limit, cursor=cursor, status=status, task_id=task_id
        )
        return [await self._view(r) for r in rows]

    async def decide(
        self, owner_id: uuid.UUID, approval_id: uuid.UUID, body: DecisionIn, meta: RequestMeta
    ) -> ApprovalView:
        found = await self.repo.get_owned(owner_id, approval_id)
        if found is None:
            raise NotFoundError("Approval request not found.")
        # Lock order shared with the engine: workflow first, then the approval.
        workflow = await self.session.get(Workflow, found.workflow_id, with_for_update=True)
        request = await self.repo.get_owned(owner_id, approval_id, lock=True)
        if workflow is None or request is None:  # pragma: no cover
            raise NotFoundError("Approval request not found.")
        await self.session.refresh(request)
        if request.status is not ApprovalStatus.PENDING:
            raise ConflictError(f"This request is already {request.status.value.lower()}.")
        if request.expires_at <= utcnow():
            raise ConflictError("This request has expired.")
        if workflow.status in TERMINAL_WORKFLOW_STATES or workflow.cancel_requested_at:
            raise ConflictError("The run this request belongs to has ended.")
        decision = ApprovalDecision(
            id=uuid7(),
            request_id=request.id,
            decided_by=owner_id,
            decision=body.decision,
            comment=body.comment,
            ip=meta.ip,
            user_agent=(meta.user_agent or "")[:512] or None,
        )
        self.session.add(decision)
        request.status = (
            ApprovalStatus.APPROVED
            if body.decision is ApprovalDecisionKind.APPROVE
            else ApprovalStatus.REJECTED
        )
        self.session.add(
            WorkflowEvent(
                workflow_id=workflow.id,
                owner_id=owner_id,
                type="approval.decided",
                payload={
                    "approval_id": str(request.id),
                    "kind": request.kind.value,
                    "decision": body.decision.value,
                    "at": utcnow().isoformat(),
                },
            )
        )
        await AuditRepository(self.session).record(
            f"approval.{body.decision.value.lower()}",
            meta,
            user_id=owner_id,
            target_type="approval_request",
            target_id=str(request.id),
            details={"kind": request.kind.value, "tool": request.tool_name},
        )
        await self.session.flush()
        await self.session.refresh(decision)
        return ApprovalView(request, decision)
