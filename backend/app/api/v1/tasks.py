from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Query, status

from app.api.deps import CurrentDep, MetaDep, SessionDep
from app.api.v1.files import to_out as file_out
from app.api.v1.results import result_out
from app.core.states import Domain, TaskStatus
from app.repositories.pagination import encode_cursor
from app.schemas.common import Page
from app.schemas.results import RerunIn, ResultOut
from app.schemas.tasks import (
    TaskCreateIn,
    TaskOut,
    TaskSettings,
    TaskSummaryOut,
    WorkflowSummary,
)
from app.services.results import ResultService
from app.services.tasks import TaskService, TaskView
from app.services.workflows import WorkflowService

router = APIRouter(prefix="/tasks", tags=["tasks"])


def to_out(view: TaskView) -> TaskOut:
    task, workflow = view.task, view.workflow
    return TaskOut(
        id=task.id,
        title=task.title,
        goal=task.goal,
        instructions=task.instructions,
        domain=task.domain,
        status=task.status,
        settings=TaskSettings.model_validate(task.settings),
        files=[file_out(f) for f in view.files],
        current_workflow=(
            WorkflowSummary(id=workflow.id, status=workflow.status, version_no=workflow.version_no)
            if workflow
            else None
        ),
        created_at=task.created_at,
        updated_at=task.updated_at,
        completed_at=task.completed_at,
    )


@router.post("", status_code=status.HTTP_201_CREATED, response_model=TaskOut)
async def create_task(
    body: TaskCreateIn, current: CurrentDep, session: SessionDep, meta: MetaDep
) -> TaskOut:
    view = await TaskService(session).create(current.user.id, body, meta)
    await session.refresh(view.task)
    return to_out(view)


@router.get("", response_model=Page[TaskSummaryOut])
async def list_tasks(
    current: CurrentDep,
    session: SessionDep,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    cursor: str | None = None,
    status_filter: Annotated[TaskStatus | None, Query(alias="status")] = None,
    domain: Domain | None = None,
    q: Annotated[str | None, Query(max_length=200)] = None,
    created_from: datetime | None = None,
    created_to: datetime | None = None,
) -> Page[TaskSummaryOut]:
    rows = await TaskService(session).list(
        current.user.id,
        limit=limit,
        cursor=cursor,
        status=status_filter,
        domain=domain,
        query=q,
        created_from=created_from,
        created_to=created_to,
    )
    has_more = len(rows) > limit
    rows = rows[:limit]
    return Page[TaskSummaryOut](
        items=[TaskSummaryOut.model_validate(r) for r in rows],
        next_cursor=encode_cursor(rows[-1].created_at, rows[-1].id) if has_more else None,
    )


@router.get("/{task_id}", response_model=TaskOut)
async def get_task(task_id: uuid.UUID, current: CurrentDep, session: SessionDep) -> TaskOut:
    return to_out(await TaskService(session).get(current.user.id, task_id))


@router.delete("/{task_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_task(
    task_id: uuid.UUID, current: CurrentDep, session: SessionDep, meta: MetaDep
) -> None:
    await TaskService(session).delete(current.user.id, task_id, meta)


@router.post("/{task_id}/cancel", status_code=status.HTTP_202_ACCEPTED, response_model=TaskOut)
async def cancel_task(
    task_id: uuid.UUID, current: CurrentDep, session: SessionDep, meta: MetaDep
) -> TaskOut:
    """Request cancellation of the task's current run. 202: the workers stop running steps
    within about a second and then mark the run and the task CANCELLED."""
    await WorkflowService(session).cancel_task(current.user.id, task_id, meta)
    return to_out(await TaskService(session).get(current.user.id, task_id))


@router.post("/{task_id}/rerun", status_code=status.HTTP_201_CREATED, response_model=TaskOut)
async def rerun_task(
    task_id: uuid.UUID,
    current: CurrentDep,
    session: SessionDep,
    meta: MetaDep,
    body: RerunIn | None = None,
) -> TaskOut:
    """Run a finished task again as a new workflow version (planning starts over). Optional
    ``instructions`` replace the task's instructions, e.g. after a rejected plan."""
    view = await TaskService(session).rerun(
        current.user.id, task_id, body.instructions if body else None, meta
    )
    await session.flush()
    await session.refresh(view.task)
    return to_out(view)


@router.get("/{task_id}/result", response_model=ResultOut)
async def get_task_result(
    task_id: uuid.UUID, current: CurrentDep, session: SessionDep
) -> ResultOut:
    """The current run's result, delivered or not (check ``delivered``). `404` until the
    report has been written."""
    return result_out(await ResultService(session).for_task(current.user.id, task_id))


@router.get("/{task_id}/workflows", response_model=list[WorkflowSummary])
async def list_task_workflows(
    task_id: uuid.UUID, current: CurrentDep, session: SessionDep
) -> list[WorkflowSummary]:
    """Every run of the task, newest first."""
    await TaskService(session).get(current.user.id, task_id)  # 404 if not the owner's
    return [
        WorkflowSummary(id=w.id, status=w.status, version_no=w.version_no)
        for w in await ResultService(session).workflows(task_id)
    ]
