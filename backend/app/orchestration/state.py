"""State changes with their events, in the caller's transaction.

Every status change goes through ``assert_transition`` and writes a ``workflow_events`` row in
the same transaction, so the event stream (SSE replay) never disagrees with the tables.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import utcnow
from app.core.states import (
    NODE_TRANSITIONS,
    TASK_TRANSITIONS,
    WORKFLOW_TRANSITIONS,
    NodeStatus,
    TaskStatus,
    WorkflowStatus,
    assert_transition,
)
from app.models import Task, Workflow, WorkflowEvent, WorkflowNode


def emit(session: AsyncSession, workflow: Workflow, type_: str, payload: dict[str, Any]) -> None:
    session.add(
        WorkflowEvent(
            workflow_id=workflow.id,
            owner_id=workflow.owner_id,
            type=type_,
            payload={**payload, "at": utcnow().isoformat()},
        )
    )


def set_workflow(
    session: AsyncSession, workflow: Workflow, new: WorkflowStatus, *, reason: str | None = None
) -> None:
    if workflow.status is new:
        return
    assert_transition(WORKFLOW_TRANSITIONS, workflow.status, new, entity="workflow")
    old = workflow.status
    workflow.status = new
    workflow.version += 1
    now = utcnow()
    if new is WorkflowStatus.RUNNING and workflow.started_at is None:
        workflow.started_at = now
    if new in (WorkflowStatus.COMPLETED, WorkflowStatus.FAILED, WorkflowStatus.CANCELLED):
        workflow.finished_at = now
        workflow.lease_owner = workflow.lease_expires_at = None
    if reason:
        workflow.failure_reason = reason[:2000]
    emit(
        session,
        workflow,
        "workflow.status",
        {"from": old.value, "to": new.value, **({"reason": reason} if reason else {})},
    )


class UnverifiedCompletionError(RuntimeError):
    """A task may only complete with a delivered result whose verification passed."""


def set_task(
    session: AsyncSession,
    workflow: Workflow,
    task: Task,
    new: TaskStatus,
    *,
    verified: bool = False,
) -> None:
    """``verified`` must be True to complete a task: the caller states that the result being
    delivered passed verification (the database also refuses a delivered, unverified
    result)."""
    if task.status is new:
        return
    if new is TaskStatus.COMPLETED and not verified:
        raise UnverifiedCompletionError(f"Task {task.id} cannot complete without verification.")
    assert_transition(TASK_TRANSITIONS, task.status, new, entity="task")
    old = task.status
    task.status = new
    task.version += 1
    if new is TaskStatus.COMPLETED:
        task.completed_at = utcnow()
    emit(
        session,
        workflow,
        "task.status",
        {"task_id": str(task.id), "from": old.value, "to": new.value},
    )


def set_node(
    session: AsyncSession,
    workflow: Workflow,
    node: WorkflowNode,
    new: NodeStatus,
    **extra: Any,
) -> None:
    if node.status is new:
        return
    assert_transition(NODE_TRANSITIONS, node.status, new, entity="node")
    old = node.status
    node.status = new
    node.version += 1
    if new is not NodeStatus.RUNNING:
        node.lease_owner = node.lease_expires_at = None
    emit(
        session,
        workflow,
        "node.status",
        {
            "node_id": str(node.id),
            "key": node.key,
            "role": node.agent_role.value,
            "from": old.value,
            "to": new.value,
            **extra,
        },
    )
