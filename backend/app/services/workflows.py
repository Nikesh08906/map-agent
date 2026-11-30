"""Reading workflows and their event stream, and cancelling a task's run, for the owner.

Workflow and event rows are protected by row-level security; nodes are reached only through
a workflow the caller owns.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import utcnow
from app.core.errors import ConflictError, NotFoundError
from app.core.states import TERMINAL_WORKFLOW_STATES
from app.models import Workflow, WorkflowEvent, WorkflowNode
from app.repositories.audit import AuditRepository, RequestMeta
from app.repositories.tasks import TaskRepository
from app.repositories.workflows import WorkflowRepository


@dataclass(frozen=True, slots=True)
class WorkflowView:
    workflow: Workflow
    nodes: list[WorkflowNode]


class WorkflowService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.repo = WorkflowRepository(session)

    async def _owned(
        self, owner_id: uuid.UUID, workflow_id: uuid.UUID, *, lock: bool = False
    ) -> Workflow:
        stmt = select(Workflow).where(Workflow.id == workflow_id, Workflow.owner_id == owner_id)
        if lock:
            stmt = stmt.with_for_update()
        workflow = (await self.session.execute(stmt)).scalar_one_or_none()
        if workflow is None:
            raise NotFoundError("Workflow not found.")
        return workflow

    async def get(self, owner_id: uuid.UUID, workflow_id: uuid.UUID) -> WorkflowView:
        workflow = await self._owned(owner_id, workflow_id)
        return WorkflowView(workflow, await self.repo.nodes(workflow.id))

    async def events(
        self, owner_id: uuid.UUID, workflow_id: uuid.UUID, after: int, limit: int
    ) -> tuple[list[WorkflowEvent], bool]:
        """Events with id > ``after``, and whether the workflow has finished (so a client
        that has read everything can stop)."""
        workflow = await self._owned(owner_id, workflow_id)
        events = await self.repo.events_after(workflow.id, after, limit)
        return events, workflow.status in TERMINAL_WORKFLOW_STATES

    async def cancel_task(self, owner_id: uuid.UUID, task_id: uuid.UUID, meta: RequestMeta) -> None:
        """Ask the workers to stop the task's current run. Running steps stop within about a
        second; the workflow and task become CANCELLED once the workers have applied it."""
        task = await TaskRepository(self.session).get_owned(owner_id, task_id)
        if task is None:
            raise NotFoundError("Task not found.")
        if task.current_workflow_id is None:
            raise ConflictError("The task has no run to cancel.")
        workflow = await self._owned(owner_id, task.current_workflow_id, lock=True)
        if workflow.status in TERMINAL_WORKFLOW_STATES:
            raise ConflictError(f"The run has already ended ({workflow.status.value}).")
        if workflow.cancel_requested_at is None:
            workflow.cancel_requested_at = utcnow()
            self.session.add(
                WorkflowEvent(
                    workflow_id=workflow.id,
                    owner_id=owner_id,
                    type="cancel.requested",
                    payload={"at": workflow.cancel_requested_at.isoformat()},
                )
            )
            await AuditRepository(self.session).record(
                "task.cancel_requested",
                meta,
                user_id=owner_id,
                target_type="task",
                target_id=str(task_id),
            )
