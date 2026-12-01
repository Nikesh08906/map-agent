from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Query

from app.api.deps import CurrentDep, MetaDep, SessionDep
from app.core.states import ApprovalStatus
from app.repositories.pagination import encode_cursor
from app.schemas.approvals import ApprovalOut, DecisionIn, DecisionOut
from app.schemas.common import Page
from app.services.approvals import ApprovalService, ApprovalView

router = APIRouter(prefix="/approvals", tags=["approvals"])


def to_out(view: ApprovalView) -> ApprovalOut:
    r, d = view.request, view.decision
    return ApprovalOut(
        id=r.id,
        task_id=r.task_id,
        workflow_id=r.workflow_id,
        node_id=r.node_id,
        kind=r.kind,
        tool_name=r.tool_name,
        action_summary=r.action_summary,
        params=r.params_redacted,
        params_hash=r.params_hash,
        risk_level=r.risk_level,
        risk_description=r.risk_description,
        status=r.status,
        expires_at=r.expires_at,
        created_at=r.created_at,
        decision=(
            DecisionOut(decision=d.decision, comment=d.comment, decided_at=d.created_at)
            if d
            else None
        ),
    )


@router.get("", response_model=Page[ApprovalOut])
async def list_approvals(
    current: CurrentDep,
    session: SessionDep,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    cursor: str | None = None,
    status_filter: Annotated[ApprovalStatus | None, Query(alias="status")] = None,
    task_id: uuid.UUID | None = None,
) -> Page[ApprovalOut]:
    views = await ApprovalService(session).list(
        current.user.id, limit=limit, cursor=cursor, status=status_filter, task_id=task_id
    )
    has_more = len(views) > limit
    views = views[:limit]
    last = views[-1].request if views else None
    return Page[ApprovalOut](
        items=[to_out(v) for v in views],
        next_cursor=encode_cursor(last.created_at, last.id) if has_more and last else None,
    )


@router.get("/{approval_id}", response_model=ApprovalOut)
async def get_approval(
    approval_id: uuid.UUID, current: CurrentDep, session: SessionDep
) -> ApprovalOut:
    return to_out(await ApprovalService(session).get(current.user.id, approval_id))


@router.post("/{approval_id}/decision", response_model=ApprovalOut)
async def decide(
    approval_id: uuid.UUID,
    body: DecisionIn,
    current: CurrentDep,
    session: SessionDep,
    meta: MetaDep,
) -> ApprovalOut:
    """Approve or reject. `409` if already decided, expired, or the run has ended. The run
    continues within about a second, once a workflow worker applies the decision."""
    view = await ApprovalService(session).decide(current.user.id, approval_id, body, meta)
    return to_out(view)
