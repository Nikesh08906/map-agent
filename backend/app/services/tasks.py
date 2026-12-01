"""Task lifecycle for the signed-in user. Planning and execution start in Phase 7; a new task
is queued with a workflow in PLANNING state, waiting for the orchestration worker."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import utcnow
from app.core.errors import AppError, ConflictError, NotFoundError
from app.core.ids import uuid7
from app.core.states import (
    TASK_TRANSITIONS,
    TERMINAL_TASK_STATES,
    Domain,
    FileStatus,
    TaskStatus,
    WorkflowStatus,
    assert_transition,
)
from app.models import File, Task, Workflow, WorkflowEvent
from app.repositories.audit import AuditRepository, RequestMeta
from app.repositories.files import FileRepository
from app.repositories.tasks import TaskRepository
from app.schemas.tasks import TaskCreateIn


class FilesNotReadyError(AppError):
    status_code = 409
    code = "files_not_ready"
    title = "Files are not ready"


@dataclass(frozen=True, slots=True)
class TaskView:
    task: Task
    files: list[File]
    workflow: Workflow | None


def derive_title(goal: str) -> str:
    first_line = goal.strip().splitlines()[0]
    return first_line if len(first_line) <= 80 else first_line[:77].rstrip() + "..."


class TaskService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.tasks = TaskRepository(session)
        self.audit = AuditRepository(session)

    def _transition(self, task: Task, new: TaskStatus) -> None:
        assert_transition(TASK_TRANSITIONS, task.status, new, entity="task")
        task.status = new
        task.version += 1

    async def create(self, owner_id: uuid.UUID, body: TaskCreateIn, meta: RequestMeta) -> TaskView:
        files = await FileRepository(self.session).get_many_owned(owner_id, body.file_ids)
        if len(files) != len(body.file_ids):
            raise NotFoundError("One or more files were not found.")
        not_ready = [f for f in files if f.status is not FileStatus.READY]
        if not_ready:
            raise FilesNotReadyError(
                "Some files are still processing or failed processing.",
                extra={"file_ids": [str(f.id) for f in not_ready]},
            )
        task = Task(
            id=uuid7(),
            owner_id=owner_id,
            title=body.title or derive_title(body.goal),
            goal=body.goal,
            instructions=body.instructions,
            settings=body.settings.model_dump(mode="json"),
            status=TaskStatus.CREATED,
            version=1,
        )
        await self.tasks.add(task)
        await self.tasks.link_files(task.id, [f.id for f in files])
        for f in files:
            f.expires_at = None  # linked files are kept with the task
        workflow = await self.tasks.add_workflow(
            Workflow(
                id=uuid7(),
                task_id=task.id,
                owner_id=owner_id,
                version_no=1,
                status=WorkflowStatus.PLANNING,
                budget={
                    "max_cost_usd": str(body.settings.max_cost_usd)
                    if body.settings.max_cost_usd
                    else None
                },
            )
        )
        task.current_workflow_id = workflow.id
        self._transition(task, TaskStatus.QUEUED)
        await self.tasks.add_event(
            WorkflowEvent(
                workflow_id=workflow.id,
                owner_id=owner_id,
                type="task.status",
                payload={
                    "task_id": str(task.id),
                    "from": TaskStatus.CREATED.value,
                    "to": TaskStatus.QUEUED.value,
                    "at": utcnow().isoformat(),
                },
            )
        )
        await self.audit.record(
            "task.created",
            meta,
            user_id=owner_id,
            target_type="task",
            target_id=str(task.id),
            details={"files": len(files)},
        )
        return TaskView(task=task, files=files, workflow=workflow)

    async def get(self, owner_id: uuid.UUID, task_id: uuid.UUID) -> TaskView:
        task = await self.tasks.get_owned(owner_id, task_id)
        if task is None:
            raise NotFoundError("Task not found.")
        files = await self.tasks.files_for(task.id)
        workflow = (
            await self.tasks.get_workflow(task.current_workflow_id)
            if task.current_workflow_id
            else None
        )
        return TaskView(task=task, files=files, workflow=workflow)

    async def list(
        self,
        owner_id: uuid.UUID,
        *,
        limit: int,
        cursor: str | None,
        status: TaskStatus | None,
        domain: Domain | None,
        query: str | None,
        created_from: datetime | None,
        created_to: datetime | None,
    ) -> list[Task]:
        return await self.tasks.list_owned(
            owner_id,
            limit=limit,
            cursor=cursor,
            status=status,
            domain=domain,
            query=query,
            created_from=created_from,
            created_to=created_to,
        )

    async def rerun(
        self,
        owner_id: uuid.UUID,
        task_id: uuid.UUID,
        instructions: str | None,
        meta: RequestMeta,
    ) -> TaskView:
        """Start a new workflow version for a finished task. Earlier versions, their results
        and files stay as they were."""
        task = await self.tasks.get_owned(owner_id, task_id, lock=True)
        if task is None:
            raise NotFoundError("Task not found.")
        if task.status not in TERMINAL_TASK_STATES:
            raise ConflictError("Only finished, failed or cancelled tasks can be run again.")
        files = await self.tasks.files_for(task.id)
        if any(f.deleted_at is not None or f.status is not FileStatus.READY for f in files):
            raise ConflictError("A file of this task was deleted or is not ready.")
        versions = await self.tasks.workflow_versions(task.id)
        if instructions is not None:
            task.instructions = instructions or None
        workflow = await self.tasks.add_workflow(
            Workflow(
                id=uuid7(),
                task_id=task.id,
                owner_id=owner_id,
                version_no=max(versions, default=0) + 1,
                status=WorkflowStatus.PLANNING,
                budget={
                    "max_cost_usd": task.settings.get("max_cost_usd"),
                },
            )
        )
        previous = task.status
        task.current_workflow_id = workflow.id
        task.completed_at = None
        self._transition(task, TaskStatus.QUEUED)
        await self.tasks.add_event(
            WorkflowEvent(
                workflow_id=workflow.id,
                owner_id=owner_id,
                type="task.status",
                payload={
                    "task_id": str(task.id),
                    "from": previous.value,
                    "to": TaskStatus.QUEUED.value,
                    "rerun": True,
                    "at": utcnow().isoformat(),
                },
            )
        )
        await self.audit.record(
            "task.rerun",
            meta,
            user_id=owner_id,
            target_type="task",
            target_id=str(task.id),
            details={"version": workflow.version_no},
        )
        return TaskView(task=task, files=files, workflow=workflow)

    async def delete(self, owner_id: uuid.UUID, task_id: uuid.UUID, meta: RequestMeta) -> None:
        task = await self.tasks.get_owned(owner_id, task_id)
        if task is None:
            raise NotFoundError("Task not found.")
        if task.status not in TERMINAL_TASK_STATES:
            raise ConflictError(
                "Only finished, failed or cancelled tasks can be deleted. Cancel the task first."
            )
        task.deleted_at = utcnow()
        await self.audit.record(
            "task.deleted", meta, user_id=owner_id, target_type="task", target_id=str(task_id)
        )
