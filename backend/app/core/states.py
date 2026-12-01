"""Single source of truth for MAP enums and state machines.

Every persisted status column uses these enums, and every status change must go through
``assert_transition``. Transitions not listed here are invalid and are never persisted.
The OpenAPI schema exports these enums, and the frontend types are generated from it.
"""

from __future__ import annotations

from collections.abc import Mapping
from enum import StrEnum

from app.core.errors import InvalidStateTransitionError


class TaskStatus(StrEnum):
    CREATED = "CREATED"
    QUEUED = "QUEUED"
    RUNNING = "RUNNING"
    WAITING_FOR_APPROVAL = "WAITING_FOR_APPROVAL"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"


class WorkflowStatus(StrEnum):
    PLANNING = "PLANNING"
    PLANNED = "PLANNED"
    RUNNING = "RUNNING"
    WAITING = "WAITING"
    VERIFYING = "VERIFYING"
    REPORTING = "REPORTING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"


class NodeStatus(StrEnum):
    """Agent-execution states from the specification, applied to workflow nodes."""

    PENDING = "PENDING"
    READY = "READY"
    RUNNING = "RUNNING"
    WAITING = "WAITING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    SKIPPED = "SKIPPED"
    CANCELLED = "CANCELLED"


class AttemptStatus(StrEnum):
    RUNNING = "RUNNING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"
    SUSPENDED = "SUSPENDED"  # paused for approval; a new attempt resumes the node


class AgentRole(StrEnum):
    MANAGER = "MANAGER"
    DATA = "DATA"
    DOCUMENT = "DOCUMENT"
    RESEARCH = "RESEARCH"
    ANALYSIS = "ANALYSIS"
    CODING = "CODING"
    VISUALIZATION = "VISUALIZATION"
    VERIFICATION = "VERIFICATION"
    REPORT = "REPORT"


class Domain(StrEnum):
    IT_SOFTWARE = "IT_SOFTWARE"
    BANKING_FINANCE = "BANKING_FINANCE"
    ECOMMERCE = "ECOMMERCE"
    MARKETING = "MARKETING"
    MANUFACTURING = "MANUFACTURING"
    LOGISTICS = "LOGISTICS"
    GENERAL = "GENERAL"


class FileStatus(StrEnum):
    UPLOADED = "UPLOADED"
    SCANNING = "SCANNING"
    PROCESSING = "PROCESSING"
    READY = "READY"
    REJECTED = "REJECTED"
    FAILED = "FAILED"


class ScanStatus(StrEnum):
    NOT_SCANNED = "NOT_SCANNED"
    CLEAN = "CLEAN"
    INFECTED = "INFECTED"
    ERROR = "ERROR"


class FileType(StrEnum):
    PDF = "PDF"
    DOCX = "DOCX"
    TXT = "TXT"
    CSV = "CSV"
    XLSX = "XLSX"
    JSON = "JSON"
    IMAGE = "IMAGE"
    ZIP = "ZIP"
    SOURCE_CODE = "SOURCE_CODE"
    MARKDOWN = "MARKDOWN"


class TaskFileRole(StrEnum):
    INPUT = "INPUT"
    REFERENCE = "REFERENCE"


class ApprovalKind(StrEnum):
    PLAN = "PLAN"
    TOOL_ACTION = "TOOL_ACTION"


class ApprovalStatus(StrEnum):
    PENDING = "PENDING"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"
    EXPIRED = "EXPIRED"
    CANCELLED = "CANCELLED"


class ApprovalDecisionKind(StrEnum):
    APPROVE = "APPROVE"
    REJECT = "REJECT"


class RiskLevel(StrEnum):
    LOW = "LOW"
    MEDIUM = "MEDIUM"
    HIGH = "HIGH"


class ToolRisk(StrEnum):
    READ_ONLY = "READ_ONLY"
    COMPUTE = "COMPUTE"
    EXTERNAL_READ = "EXTERNAL_READ"
    CODE_EXECUTION = "CODE_EXECUTION"
    EXTERNAL_WRITE = "EXTERNAL_WRITE"


class VerificationStatus(StrEnum):
    PASS = "PASS"  # noqa: S105 - not a password
    FAIL = "FAIL"


class ArtifactKind(StrEnum):
    REPORT_PDF = "REPORT_PDF"
    REPORT_DOCX = "REPORT_DOCX"
    REPORT_MD = "REPORT_MD"
    DATASET_CSV = "DATASET_CSV"
    DATASET_PARQUET = "DATASET_PARQUET"
    DATASET_JSON = "DATASET_JSON"
    CHART_SVG = "CHART_SVG"
    CHART_PNG = "CHART_PNG"
    CODE_PATCH = "CODE_PATCH"
    CODE_FILE = "CODE_FILE"
    OTHER = "OTHER"


class ExportStatus(StrEnum):
    PENDING = "PENDING"
    RUNNING = "RUNNING"
    DONE = "DONE"
    FAILED = "FAILED"
    EXPIRED = "EXPIRED"  # its files were removed by the retention sweep


class ProviderName(StrEnum):
    GEMINI = "GEMINI"
    GROQ = "GROQ"
    OPENROUTER = "OPENROUTER"
    MISTRAL = "MISTRAL"
    MOCK = "MOCK"


class LogLevel(StrEnum):
    DEBUG = "DEBUG"
    INFO = "INFO"
    WARNING = "WARNING"
    ERROR = "ERROR"


# --- State machines --------------------------------------------------------------------------

TASK_TRANSITIONS: Mapping[TaskStatus, frozenset[TaskStatus]] = {
    TaskStatus.CREATED: frozenset({TaskStatus.QUEUED, TaskStatus.FAILED, TaskStatus.CANCELLED}),
    TaskStatus.QUEUED: frozenset(
        {
            TaskStatus.RUNNING,
            TaskStatus.WAITING_FOR_APPROVAL,
            TaskStatus.FAILED,
            TaskStatus.CANCELLED,
        }
    ),
    TaskStatus.RUNNING: frozenset(
        {
            TaskStatus.WAITING_FOR_APPROVAL,
            TaskStatus.COMPLETED,
            TaskStatus.FAILED,
            TaskStatus.CANCELLED,
        }
    ),
    TaskStatus.WAITING_FOR_APPROVAL: frozenset(
        {TaskStatus.RUNNING, TaskStatus.FAILED, TaskStatus.CANCELLED}
    ),
    # A re-run of a finished task starts a new workflow version and re-queues the task.
    TaskStatus.COMPLETED: frozenset({TaskStatus.QUEUED}),
    TaskStatus.FAILED: frozenset({TaskStatus.QUEUED}),
    TaskStatus.CANCELLED: frozenset({TaskStatus.QUEUED}),
}

_WF_ACTIVE_END = frozenset({WorkflowStatus.FAILED, WorkflowStatus.CANCELLED})
WORKFLOW_TRANSITIONS: Mapping[WorkflowStatus, frozenset[WorkflowStatus]] = {
    WorkflowStatus.PLANNING: frozenset({WorkflowStatus.PLANNED}) | _WF_ACTIVE_END,
    WorkflowStatus.PLANNED: frozenset({WorkflowStatus.RUNNING}) | _WF_ACTIVE_END,
    WorkflowStatus.RUNNING: frozenset({WorkflowStatus.WAITING, WorkflowStatus.VERIFYING})
    | _WF_ACTIVE_END,
    WorkflowStatus.WAITING: frozenset({WorkflowStatus.RUNNING}) | _WF_ACTIVE_END,
    # FAIL with repair budget left sends the workflow back to RUNNING.
    WorkflowStatus.VERIFYING: frozenset({WorkflowStatus.REPORTING, WorkflowStatus.RUNNING})
    | _WF_ACTIVE_END,
    WorkflowStatus.REPORTING: frozenset({WorkflowStatus.COMPLETED}) | _WF_ACTIVE_END,
    WorkflowStatus.COMPLETED: frozenset(),
    WorkflowStatus.FAILED: frozenset(),
    WorkflowStatus.CANCELLED: frozenset(),
}

NODE_TRANSITIONS: Mapping[NodeStatus, frozenset[NodeStatus]] = {
    NodeStatus.PENDING: frozenset({NodeStatus.READY, NodeStatus.SKIPPED, NodeStatus.CANCELLED}),
    NodeStatus.READY: frozenset({NodeStatus.RUNNING, NodeStatus.CANCELLED}),
    NodeStatus.RUNNING: frozenset(
        {
            NodeStatus.COMPLETED,
            NodeStatus.FAILED,
            NodeStatus.WAITING,
            NodeStatus.READY,
            NodeStatus.CANCELLED,
        }
    ),
    NodeStatus.WAITING: frozenset(
        {NodeStatus.READY, NodeStatus.FAILED, NodeStatus.SKIPPED, NodeStatus.CANCELLED}
    ),
    NodeStatus.COMPLETED: frozenset(),
    NodeStatus.FAILED: frozenset(),
    NodeStatus.SKIPPED: frozenset(),
    NodeStatus.CANCELLED: frozenset(),
}

TERMINAL_TASK_STATES = frozenset({TaskStatus.COMPLETED, TaskStatus.FAILED, TaskStatus.CANCELLED})
TERMINAL_WORKFLOW_STATES = frozenset(
    {WorkflowStatus.COMPLETED, WorkflowStatus.FAILED, WorkflowStatus.CANCELLED}
)
TERMINAL_NODE_STATES = frozenset(
    {NodeStatus.COMPLETED, NodeStatus.FAILED, NodeStatus.SKIPPED, NodeStatus.CANCELLED}
)


def assert_transition[S: StrEnum](
    table: Mapping[S, frozenset[S]], current: S, new: S, *, entity: str
) -> None:
    """Raise ``InvalidStateTransitionError`` unless ``current -> new`` is allowed."""
    if new not in table[current]:
        raise InvalidStateTransitionError(
            f"{entity} cannot move from {current.value} to {new.value}",
            extra={"entity": entity, "from": current.value, "to": new.value},
        )
