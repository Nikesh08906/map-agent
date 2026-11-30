from __future__ import annotations

import pytest

from app.core.errors import InvalidStateTransitionError
from app.core.states import (
    NODE_TRANSITIONS,
    TASK_TRANSITIONS,
    TERMINAL_NODE_STATES,
    TERMINAL_WORKFLOW_STATES,
    WORKFLOW_TRANSITIONS,
    NodeStatus,
    TaskStatus,
    WorkflowStatus,
    assert_transition,
)


def test_every_state_has_a_transition_entry() -> None:
    assert set(TASK_TRANSITIONS) == set(TaskStatus)
    assert set(WORKFLOW_TRANSITIONS) == set(WorkflowStatus)
    assert set(NODE_TRANSITIONS) == set(NodeStatus)


def test_terminal_node_and_workflow_states_have_no_exits() -> None:
    for state in TERMINAL_NODE_STATES:
        assert NODE_TRANSITIONS[state] == frozenset()
    for wf_state in TERMINAL_WORKFLOW_STATES:
        assert WORKFLOW_TRANSITIONS[wf_state] == frozenset()


@pytest.mark.parametrize(
    ("current", "new"),
    [
        (TaskStatus.CREATED, TaskStatus.QUEUED),
        (TaskStatus.QUEUED, TaskStatus.WAITING_FOR_APPROVAL),
        (TaskStatus.WAITING_FOR_APPROVAL, TaskStatus.RUNNING),
        (TaskStatus.RUNNING, TaskStatus.COMPLETED),
        (TaskStatus.FAILED, TaskStatus.QUEUED),
    ],
)
def test_valid_task_transitions(current: TaskStatus, new: TaskStatus) -> None:
    assert_transition(TASK_TRANSITIONS, current, new, entity="task")


@pytest.mark.parametrize(
    ("current", "new"),
    [
        (TaskStatus.CREATED, TaskStatus.COMPLETED),  # can't skip execution
        (TaskStatus.QUEUED, TaskStatus.COMPLETED),
        (TaskStatus.WAITING_FOR_APPROVAL, TaskStatus.COMPLETED),  # approval can't complete
        (TaskStatus.COMPLETED, TaskStatus.RUNNING),
        (TaskStatus.CANCELLED, TaskStatus.COMPLETED),
    ],
)
def test_invalid_task_transitions_raise(current: TaskStatus, new: TaskStatus) -> None:
    with pytest.raises(InvalidStateTransitionError) as info:
        assert_transition(TASK_TRANSITIONS, current, new, entity="task")
    assert info.value.extra == {"entity": "task", "from": current.value, "to": new.value}


def test_workflow_cannot_complete_without_verification_and_reporting() -> None:
    for state in (WorkflowStatus.PLANNING, WorkflowStatus.RUNNING, WorkflowStatus.VERIFYING):
        with pytest.raises(InvalidStateTransitionError):
            assert_transition(
                WORKFLOW_TRANSITIONS, state, WorkflowStatus.COMPLETED, entity="workflow"
            )
    assert_transition(
        WORKFLOW_TRANSITIONS, WorkflowStatus.REPORTING, WorkflowStatus.COMPLETED, entity="workflow"
    )


def test_node_retry_and_approval_paths() -> None:
    assert_transition(NODE_TRANSITIONS, NodeStatus.RUNNING, NodeStatus.READY, entity="node")
    assert_transition(NODE_TRANSITIONS, NodeStatus.RUNNING, NodeStatus.WAITING, entity="node")
    assert_transition(NODE_TRANSITIONS, NodeStatus.WAITING, NodeStatus.READY, entity="node")
    with pytest.raises(InvalidStateTransitionError):
        assert_transition(NODE_TRANSITIONS, NodeStatus.WAITING, NodeStatus.COMPLETED, entity="node")
    with pytest.raises(InvalidStateTransitionError):
        assert_transition(NODE_TRANSITIONS, NodeStatus.PENDING, NodeStatus.RUNNING, entity="node")


def test_a_task_cannot_complete_without_verification() -> None:
    import uuid

    from app.models import Task, Workflow
    from app.orchestration.state import UnverifiedCompletionError, set_task

    class _Session:
        def __init__(self) -> None:
            self.added: list[object] = []

        def add(self, row: object) -> None:
            self.added.append(row)

    task = Task(id=uuid.uuid4(), status=TaskStatus.RUNNING, version=1)
    wf = Workflow(id=uuid.uuid4(), owner_id=uuid.uuid4())
    session = _Session()
    with pytest.raises(UnverifiedCompletionError):
        set_task(session, wf, task, TaskStatus.COMPLETED)  # type: ignore[arg-type]
    assert task.status is TaskStatus.RUNNING and session.added == []
    set_task(session, wf, task, TaskStatus.COMPLETED, verified=True)  # type: ignore[arg-type]
    assert task.status is TaskStatus.COMPLETED and len(session.added) == 1
