"""Workflow plan and progress, and its event stream.

``GET /workflows/{id}/events`` returns a page of events as JSON. ``/events/stream`` serves the
same events as Server-Sent Events: each event carries its id, and a client that reconnects
with ``Last-Event-ID`` (or ``?after=``) gets everything it missed, because events are rows in
Postgres written in the same transaction as the change they describe.
"""

from __future__ import annotations

import asyncio
import json
import time
import uuid
from collections.abc import AsyncIterator
from typing import Annotated

from fastapi import APIRouter, Depends, Header, Query, Request
from fastapi.responses import StreamingResponse

from app.api.deps import CurrentDep, SessionDep, get_database
from app.db.session import Database, set_rls_user
from app.models import WorkflowEvent
from app.schemas.workflows import EventOut, EventPage, NodeOut, WorkflowOut
from app.services.workflows import WorkflowService, WorkflowView

router = APIRouter(prefix="/workflows", tags=["workflows"])

POLL_SECONDS = 1.0
HEARTBEAT_SECONDS = 15.0
# Streams end after this long; clients reconnect with Last-Event-ID and lose nothing.
MAX_STREAM_SECONDS = 15 * 60


def to_out(view: WorkflowView) -> WorkflowOut:
    wf, plan = view.workflow, view.workflow.plan or {}
    superseded = set(plan.get("superseded", []))
    repairs = plan.get("repairs", {})
    return WorkflowOut(
        id=wf.id,
        task_id=wf.task_id,
        version_no=wf.version_no,
        status=wf.status,
        domain=plan.get("domain"),
        rationale=wf.plan_rationale,
        criteria=list(plan.get("criteria", [])),
        nodes=[
            NodeOut(
                id=n.id,
                key=n.key,
                role=n.agent_role,
                objective=n.objective,
                status=n.status,
                depends_on=[b["from"] for b in n.input_bindings],
                is_system=n.is_system,
                attempts=n.attempts,
                max_attempts=n.max_attempts,
                condition=n.condition,
                superseded=n.key in superseded,
                repair_round=int(repairs.get(n.key, {}).get("round", 0)),
                updated_at=n.updated_at,
            )
            for n in view.nodes
        ],
        repair_rounds=wf.repair_rounds,
        cancel_requested=wf.cancel_requested_at is not None,
        failure_reason=wf.failure_reason,
        usage_tokens=wf.usage_tokens,
        started_at=wf.started_at,
        finished_at=wf.finished_at,
        created_at=wf.created_at,
    )


def event_out(e: WorkflowEvent) -> EventOut:
    return EventOut(id=e.id, type=e.type, payload=e.payload, created_at=e.created_at)


@router.get("/{workflow_id}", response_model=WorkflowOut)
async def get_workflow(
    workflow_id: uuid.UUID, current: CurrentDep, session: SessionDep
) -> WorkflowOut:
    return to_out(await WorkflowService(session).get(current.user.id, workflow_id))


@router.get("/{workflow_id}/events", response_model=EventPage)
async def list_events(
    workflow_id: uuid.UUID,
    current: CurrentDep,
    session: SessionDep,
    after: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=500)] = 200,
) -> EventPage:
    events, finished = await WorkflowService(session).events(
        current.user.id, workflow_id, after, limit
    )
    return EventPage(
        items=[event_out(e) for e in events],
        last_id=events[-1].id if events else after,
        finished=finished and len(events) < limit,
    )


def _sse(event: EventOut) -> str:
    data = json.dumps(
        {"type": event.type, "payload": event.payload, "created_at": event.created_at.isoformat()},
        separators=(",", ":"),
    )
    return f"id: {event.id}\nevent: {event.type}\ndata: {data}\n\n"


@router.get(
    "/{workflow_id}/events/stream",
    response_class=StreamingResponse,
    responses={200: {"content": {"text/event-stream": {}}}},
)
async def stream_events(
    workflow_id: uuid.UUID,
    request: Request,
    current: CurrentDep,
    session: SessionDep,
    db: Annotated[Database, Depends(get_database)],
    after: Annotated[int | None, Query(ge=0)] = None,
    last_event_id: Annotated[str | None, Header()] = None,
) -> StreamingResponse:
    owner_id = current.user.id
    await WorkflowService(session).get(owner_id, workflow_id)  # 404 before streaming starts
    cursor = after or 0
    if last_event_id and last_event_id.isdigit():
        cursor = max(cursor, int(last_event_id))

    async def events() -> AsyncIterator[str]:
        nonlocal cursor
        started = last_beat = time.monotonic()
        yield "retry: 2000\n\n"
        while time.monotonic() - started < MAX_STREAM_SECONDS:
            # A short transaction per poll: a stream never holds a connection while idle.
            async with db.sessionmaker() as s:
                set_rls_user(s, owner_id)
                batch, finished = await WorkflowService(s).events(
                    owner_id, workflow_id, cursor, 200
                )
            for e in batch:
                cursor = e.id
                yield _sse(event_out(e))
            if finished and not batch:
                yield "event: end\ndata: {}\n\n"
                return
            if batch:
                continue
            if await request.is_disconnected():
                return
            if time.monotonic() - last_beat >= HEARTBEAT_SECONDS:
                last_beat = time.monotonic()
                yield ": keep-alive\n\n"
            await asyncio.sleep(POLL_SECONDS)

    return StreamingResponse(
        events(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
