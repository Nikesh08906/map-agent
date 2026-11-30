"""The workflow engine: plans workflows, runs ready steps, recovers lost work.

Durable by design: all state lives in Postgres. A worker claims one planning workflow or one
ready step at a time with a lease (``SKIP LOCKED``), renews the lease while it works, and
writes the outcome in one transaction. If a worker dies, the reaper returns its step to
READY when the lease expires (counting the attempt), so another worker continues; agents'
checkpoints make the re-run cheap. Several workers can run side by side.

Step outcomes:
- success: output stored, hand-offs recorded, dependants promoted (or skipped by condition);
- approval needed: an approval request is created and the step waits; once the owner decides,
  the step runs again (approved: the tool runs; rejected or expired: the tool is denied);
- retryable failure: back to READY after a backoff, up to ``max_attempts``;
- anything else: the step fails and the workflow fails with the reason.
The Verification step gates delivery: only PASS produces a delivered result. A FAIL with a
retry recommendation starts a repair round (see ``repair.py``), at most ``max_repair_rounds``.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import os
import socket
import tempfile
import time
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

from pydantic import ValidationError
from sqlalchemy import select, update

from app.agents.base import (
    Agent,
    AgentContext,
    AgentInputError,
    CancellationToken,
    CancelledError,
)
from app.agents.manager.agent import AgentOption, ManagerAgent, ManagerAgentInput, PlanningFile
from app.agents.registry import IMPLEMENTED
from app.core.clock import utcnow
from app.core.config import Settings
from app.core.ids import uuid7
from app.core.states import (
    TERMINAL_WORKFLOW_STATES,
    AgentRole,
    ApprovalKind,
    ApprovalStatus,
    ArtifactKind,
    AttemptStatus,
    LogLevel,
    NodeStatus,
    RiskLevel,
    TaskStatus,
    ToolRisk,
    VerificationStatus,
    WorkflowStatus,
)
from app.db.session import Database
from app.models import (
    AgentExecution,
    AgentOutput,
    ApprovalRequest,
    Artifact,
    ExecutionLog,
    Handoff,
    Result,
    Task,
    ToolCall,
    VerificationReport,
    Workflow,
    WorkflowEdge,
    WorkflowNode,
)
from app.observability.logging import get_logger
from app.orchestration.exports import ExportRunner, enqueue
from app.orchestration.inputs import NoInputError, StepSpec, Upstream, build_input, has
from app.orchestration.plan import (
    ROLE_PARAMS,
    SYSTEM_ROLES,
    FileInfo,
    PlanError,
    ValidatedPlan,
    ancestors,
    validate_plan,
)
from app.orchestration.repair import GraphNode, plan_repair
from app.orchestration.state import emit, set_node, set_task, set_workflow
from app.orchestration.usage import DbUsageSink
from app.providers.budget import Budget
from app.providers.client import LLMClient
from app.providers.types import BudgetExceededError, ProviderError
from app.repositories.tasks import TaskRepository
from app.repositories.workflows import WorkflowRepository
from app.storage.base import ObjectNotFoundError, ObjectStore
from app.tools.base import ApprovalRequiredError, Tool, ToolError, ToolRuntime
from app.tools.context import ToolCallEvent, ToolContext
from app.tools.registry import build_tools
from app.tools.workspace import WorkspaceCheckpoints

log = get_logger("engine")

ACTIVE_RUN = (WorkflowStatus.RUNNING, WorkflowStatus.VERIFYING, WorkflowStatus.REPORTING)
RISK_LEVEL = {
    ToolRisk.CODE_EXECUTION: RiskLevel.HIGH,
    ToolRisk.EXTERNAL_WRITE: RiskLevel.HIGH,
    ToolRisk.EXTERNAL_READ: RiskLevel.MEDIUM,
}
RISK_TEXT = {
    ToolRisk.CODE_EXECUTION: "Runs code in the isolated sandbox.",
    ToolRisk.EXTERNAL_WRITE: "Changes something outside MAP.",
    ToolRisk.EXTERNAL_READ: "Sends these values to an outside service.",
}


@dataclass
class EngineConfig:
    lease: timedelta = timedelta(minutes=2)
    approval_ttl: timedelta = timedelta(hours=24)
    retry_backoff_s: float = 5.0
    max_attempts: int = 3
    poll_interval_s: float = 1.0
    concurrency: int = 4
    cancel_poll_s: float = 1.0
    max_repair_rounds: int = 2


@dataclass
class Engine:
    db: Database
    store: ObjectStore
    settings: Settings
    llm: LLMClient
    config: EngineConfig = field(default_factory=EngineConfig)
    worker_id: str = field(default_factory=lambda: f"{socket.gethostname()}:{os.getpid()}")
    scratch_root: Path = field(default_factory=lambda: Path(tempfile.gettempdir()))
    # Tests use this to give tools stand-in transports (sandbox, search, web).
    configure_runtime: Callable[[ToolRuntime], None] | None = None
    agents: Mapping[AgentRole, Agent[Any, Any]] = field(
        default_factory=lambda: {cls.role: cls() for cls in IMPLEMENTED}
    )
    tools: Mapping[str, Tool[Any, Any]] = field(default_factory=build_tools)
    # Renders delivered results to PDF/DOCX/CSV/JSON alongside the steps.
    exports: ExportRunner | None = None

    def __post_init__(self) -> None:
        if self.exports is None:
            self.exports = ExportRunner(
                self.db,
                self.store,
                self.settings,
                scratch_root=self.scratch_root,
                worker_id=self.worker_id,
            )

    # ------------------------------------------------------------------ loop

    async def tick(self) -> bool:
        """One round of housekeeping and at most one plan plus a batch of steps.
        Returns True if anything was done."""
        did = await self.reap()
        did = await self.process_cancellations() or did
        did = await self.apply_decisions() or did
        did = await self.plan_one() or did
        assert self.exports is not None  # noqa: S101 - set in __post_init__
        did = await self.exports.sweep() or did
        ran = await asyncio.gather(
            *(self.run_one() for _ in range(self.config.concurrency)), self.exports.run_one()
        )
        return did or any(ran)

    async def run_forever(self, stop: asyncio.Event) -> None:
        log.info("engine.started", worker=self.worker_id)
        while not stop.is_set():
            try:
                busy = await self.tick()
            except Exception:  # keep the worker alive; the lease protects the work
                log.exception("engine.tick_failed")
                busy = False
            if not busy:
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(stop.wait(), self.config.poll_interval_s)

    # ------------------------------------------------------------------ planning

    def available_roles(self) -> list[AgentRole]:
        return [
            role
            for role, agent in self.agents.items()
            if role not in SYSTEM_ROLES
            and self.llm.available_route(role)
            and type(agent).unavailable_reason(self.settings) is None
        ]

    async def plan_one(self) -> bool:
        now = utcnow()
        async with self.db.system_session() as session, session.begin():
            wf = await WorkflowRepository(session).claim_planning(
                self.worker_id, now, self.config.lease
            )
            if wf is None:
                return False
            task = await session.get(Task, wf.task_id)
            files = await TaskRepository(session).files_for(wf.task_id)
            wf_id = wf.id
        if task is None:  # pragma: no cover - FK guarantees it
            return True
        infos = [
            FileInfo(id=f.id, name=f.original_name, type=f.detected_type)
            for f in files
            if f.detected_type is not None
        ]
        reason: str | None = None
        validated: ValidatedPlan | None = None
        try:
            validated = await self._plan(wf_id, task, infos)
        except PlanError as exc:
            reason = f"The plan was rejected: {exc}"
        except BudgetExceededError as exc:
            reason = f"Planning stopped: {exc}"
        except ProviderError as exc:
            reason = f"Planning failed: the AI provider reported {exc.kind.value}."
        except (AgentInputError, ValidationError) as exc:
            reason = f"Planning failed: {str(exc)[:300]}"

        async with self.db.system_session() as session, session.begin():
            repo = WorkflowRepository(session)
            wf2 = await repo.get(wf_id, lock=True)
            task2 = await session.get(Task, task.id, with_for_update=True)
            if wf2 is None or task2 is None or wf2.status is not WorkflowStatus.PLANNING:
                return True
            if wf2.lease_owner != self.worker_id:
                return True  # someone else took over after our lease expired
            if validated is None:
                set_workflow(session, wf2, WorkflowStatus.FAILED, reason=reason)
                set_task(session, wf2, task2, TaskStatus.FAILED)
                return True
            await self._persist_plan(session, wf2, task2, validated)
        return True

    async def _plan(
        self, workflow_id: uuid.UUID, task: Task, files: list[FileInfo]
    ) -> ValidatedPlan:
        available = self.available_roles()
        options = [
            AgentOption(
                role=role,
                description=type(self.agents[role]).description,
                params=sorted(ROLE_PARAMS.get(role, frozenset())),
            )
            for role in available
        ]
        if not options:
            raise AgentInputError("No agent can run: no AI provider is configured.")
        manager = self.agents[AgentRole.MANAGER]
        assert isinstance(manager, ManagerAgent)  # noqa: S101 - registry invariant
        llm = self.llm.bind(
            budget=Budget(max_tokens=self.settings.budget_max_tokens // 10),
            usage_sink=DbUsageSink(self.db, owner_id=task.owner_id, workflow_id=workflow_id),
        )
        feedback: list[str] = []
        for _ in range(2):  # the proposal, then one repair round with the validator's reasons
            out = await manager.run(
                ManagerAgentInput(
                    goal=task.goal,
                    instructions=task.instructions or "",
                    files=[PlanningFile(id=f.id, name=f.name, type=f.type) for f in files],
                    agents=options,
                    feedback=feedback,
                ),
                AgentContext(
                    owner_id=task.owner_id,
                    task_id=task.id,
                    tools=ToolContext(
                        {}, self._runtime(task, workflow_id, None, files=[]), allowed=frozenset()
                    ),
                    llm=llm,
                    workflow_id=workflow_id,
                ),
            )
            try:
                return validate_plan(out.proposal, files=files, available=available, goal=task.goal)
            except PlanError as exc:
                feedback = exc.errors
        raise PlanError(feedback)

    async def _persist_plan(
        self, session: Any, wf: Workflow, task: Task, plan: ValidatedPlan
    ) -> None:
        wf.plan = plan.model_dump(mode="json")
        wf.plan_rationale = plan.rationale
        wf.lease_owner = wf.lease_expires_at = None
        task.domain = plan.domain
        ids: dict[str, uuid.UUID] = {}
        for spec in plan.nodes:
            agent = self.agents[spec.role]
            node = WorkflowNode(
                id=uuid7(),
                workflow_id=wf.id,
                key=spec.key,
                agent_role=spec.role,
                objective=spec.objective,
                input_bindings=[{"from": d} for d in spec.depends_on],
                tools=sorted(type(agent).allowed_tools),
                condition=spec.condition.model_dump() if spec.condition else None,
                retry_policy={"backoff_s": self.config.retry_backoff_s},
                timeout_s=type(agent).default_timeout_s,
                is_system=spec.is_system,
                status=NodeStatus.PENDING,
                attempts=0,
                max_attempts=self.config.max_attempts,
                version=1,
            )
            ids[spec.key] = node.id
            session.add(node)
        await session.flush()  # nodes before edges: the edge FKs need them
        for spec in plan.nodes:
            for dep in spec.depends_on:
                session.add(
                    WorkflowEdge(workflow_id=wf.id, from_node_id=ids[dep], to_node_id=ids[spec.key])
                )
        await session.flush()
        set_workflow(session, wf, WorkflowStatus.PLANNED)
        emit(
            session,
            wf,
            "plan.ready",
            {"nodes": [{"key": s.key, "role": s.role.value} for s in plan.nodes]},
        )
        if task.settings.get("require_plan_approval", True):
            digest = hashlib.sha256(
                json.dumps(wf.plan, sort_keys=True, separators=(",", ":")).encode()
            ).hexdigest()
            approval = ApprovalRequest(
                id=uuid7(),
                owner_id=wf.owner_id,
                task_id=task.id,
                workflow_id=wf.id,
                node_id=None,
                kind=ApprovalKind.PLAN,
                tool_name=None,
                action_summary=f"Run a plan of {len(plan.nodes)} steps.",
                params_redacted={"steps": [s.key for s in plan.nodes]},
                params_hash=digest,
                risk_level=RiskLevel.LOW,
                risk_description="Starts the agents in this plan.",
                status=ApprovalStatus.PENDING,
                expires_at=utcnow() + timedelta(days=7),
            )
            session.add(approval)
            set_task(session, wf, task, TaskStatus.WAITING_FOR_APPROVAL)
            emit(
                session, wf, "approval.requested", {"approval_id": str(approval.id), "kind": "PLAN"}
            )
        else:
            await self._start(session, wf, task)

    async def _start(self, session: Any, wf: Workflow, task: Task) -> None:
        """PLANNED -> RUNNING, and the root steps become READY."""
        set_workflow(session, wf, WorkflowStatus.RUNNING)
        set_task(session, wf, task, TaskStatus.RUNNING)
        await self._promote(session, wf)

    async def start_workflow(self, workflow_id: uuid.UUID) -> None:
        """Start a planned workflow (used after plan approval)."""
        async with self.db.system_session() as session, session.begin():
            wf = await WorkflowRepository(session).get(workflow_id, lock=True)
            if wf is None or wf.status is not WorkflowStatus.PLANNED:
                return
            task = await session.get(Task, wf.task_id, with_for_update=True)
            if task is None:
                return
            await self._start(session, wf, task)

    # ------------------------------------------------------------------ promotion

    async def _promote(self, session: Any, wf: Workflow) -> None:
        """PENDING steps whose dependencies are done become READY, or SKIPPED when their
        condition fails or they have nothing to work on. Repeats until nothing changes."""
        repo = WorkflowRepository(session)
        nodes = await repo.nodes(wf.id, lock=True)
        by_key = {n.key: n for n in nodes}
        deps = {n.key: [b["from"] for b in n.input_bindings] for n in nodes}
        outputs = await repo.outputs([n.output_id for n in nodes if n.output_id])
        changed = True
        while changed:
            changed = False
            for node in nodes:
                if node.status is not NodeStatus.PENDING:
                    continue
                parents = [by_key[d] for d in deps[node.key]]
                if any(p.status not in (NodeStatus.COMPLETED, NodeStatus.SKIPPED) for p in parents):
                    continue
                skip = self._skip_reason(wf, node, by_key, deps, outputs)
                if skip:
                    set_node(session, wf, node, NodeStatus.SKIPPED, reason=skip)
                else:
                    set_node(session, wf, node, NodeStatus.READY)
                changed = True

    def _skip_reason(
        self,
        wf: Workflow,
        node: WorkflowNode,
        by_key: dict[str, WorkflowNode],
        deps: dict[str, list[str]],
        outputs: dict[uuid.UUID, AgentOutput],
    ) -> str | None:
        if node.condition:
            ref = by_key.get(node.condition["node"])
            out = outputs.get(ref.output_id) if ref and ref.output_id else None
            if out is None or not has(out.payload, node.condition["has"]):
                return (
                    f"Condition not met: {node.condition['node']} has no {node.condition['has']}."
                )
        if node.agent_role in (AgentRole.ANALYSIS, AgentRole.VISUALIZATION):
            try:
                build_input(
                    self._step(wf, node),
                    self._upstream(node.key, by_key, deps, outputs),
                    goal="-" * 3,
                    criteria=[],
                )
            except NoInputError as exc:
                return str(exc)
        return None

    # ------------------------------------------------------------------ running steps

    def _step(self, wf: Workflow, node: WorkflowNode) -> StepSpec:
        plan = wf.plan or {}
        repair = plan.get("repairs", {}).get(node.key, {})
        root = repair.get("of", node.key)
        spec = next((s for s in plan.get("nodes", []) if s["key"] == root), None)
        objective = node.objective
        if repair.get("instructions"):
            fixes = " ".join(f"({i}) {t}" for i, t in enumerate(repair["instructions"], 1))
            objective = (
                f"{objective}\n\nThe previous attempt did not pass verification. "
                f"Address these points: {fixes}"
            )[:3900]
        return StepSpec(
            key=node.key,
            role=node.agent_role,
            objective=objective,
            file_ids=[uuid.UUID(i) for i in (spec or {}).get("file_ids", [])],
            params=(spec or {}).get("params", {}),
        )

    def _upstream(
        self,
        key: str,
        by_key: dict[str, WorkflowNode],
        deps: dict[str, list[str]],
        outputs: dict[uuid.UUID, AgentOutput],
    ) -> list[Upstream]:
        found: list[Upstream] = []
        for anc in sorted(ancestors(key, deps), key=lambda k: list(by_key).index(k)):
            n = by_key[anc]
            if n.status is NodeStatus.COMPLETED and n.output_id and n.output_id in outputs:
                found.append(
                    Upstream(
                        key=n.key,
                        role=n.agent_role,
                        node_id=n.id,
                        output_id=n.output_id,
                        payload=outputs[n.output_id].payload,
                    )
                )
        return found

    def _runtime(
        self,
        task: Task,
        workflow_id: uuid.UUID,
        node_id: uuid.UUID | None,
        *,
        files: list[uuid.UUID],
    ) -> ToolRuntime:
        scratch = self.scratch_root / f"map-{workflow_id}-{node_id or 'plan'}"
        scratch.mkdir(parents=True, exist_ok=True)
        rt = ToolRuntime(
            owner_id=task.owner_id,
            task_id=task.id,
            db=self.db,
            store=self.store,
            settings=self.settings,
            scratch=scratch,
            allowed_file_ids=frozenset(files),
            workflow_id=workflow_id,
            node_id=node_id,
        )
        if self.configure_runtime:
            self.configure_runtime(rt)
        return rt

    async def run_one(self) -> bool:
        now = utcnow()
        async with self.db.system_session() as session, session.begin():
            repo = WorkflowRepository(session)
            claimed = await repo.claim_ready_node(self.worker_id, now, self.config.lease)
            if claimed is None:
                return False
            wf, node = claimed
            set_node(session, wf, node, NodeStatus.RUNNING, attempt=node.attempts + 1)
            node.lease_owner = self.worker_id
            node.lease_expires_at = now + self.config.lease
            node.attempts += 1
            execution = AgentExecution(
                id=uuid7(),
                node_id=node.id,
                attempt_no=node.attempts,
                agent_role=node.agent_role,
                agent_version=type(self.agents[node.agent_role]).version,
                status=AttemptStatus.RUNNING,
                input={},
                worker_id=self.worker_id,
                started_at=now,
            )
            session.add(execution)
            if node.agent_role is AgentRole.VERIFICATION and wf.status is WorkflowStatus.RUNNING:
                set_workflow(session, wf, WorkflowStatus.VERIFYING)
            elif node.agent_role is AgentRole.REPORT and wf.status is WorkflowStatus.VERIFYING:
                set_workflow(session, wf, WorkflowStatus.REPORTING)
            task = await session.get(Task, wf.task_id)
            nodes = await repo.nodes(wf.id)
            outputs = await repo.outputs([n.output_id for n in nodes if n.output_id])
            by_key = {n.key: n for n in nodes}
            deps = {n.key: [b["from"] for b in n.input_bindings] for n in nodes}
            upstream = self._upstream(node.key, by_key, deps, outputs)
            step = self._step(wf, node)
            node_id, wf_id, exec_id = node.id, wf.id, execution.id
            criteria = list((wf.plan or {}).get("criteria", []))
            used_tokens = wf.usage_tokens
            budget_cost = wf.budget.get("max_cost_usd")
            used_cost = wf.usage_cost_usd
        if task is None:  # pragma: no cover
            return True
        outcome = await self._execute(
            task, wf_id, node_id, exec_id, step, upstream, criteria,
            used_tokens=used_tokens, budget_cost=budget_cost, used_cost=used_cost,
        )  # fmt: skip
        await self._finish(wf_id, node_id, exec_id, upstream, outcome)
        return True

    async def _execute(
        self,
        task: Task,
        wf_id: uuid.UUID,
        node_id: uuid.UUID,
        exec_id: uuid.UUID,
        step: StepSpec,
        upstream: list[Upstream],
        criteria: list[str],
        *,
        used_tokens: int,
        budget_cost: str | None,
        used_cost: Decimal,
    ) -> Outcome:
        started = time.monotonic()
        try:
            built = build_input(
                step, upstream, goal=task.goal, criteria=criteria, domain=task.domain
            )
        except NoInputError as exc:
            return Outcome("failed", error_kind="no_input", message=str(exc))
        except (ValidationError, KeyError, ValueError) as exc:
            return Outcome("failed", error_kind="bad_input", message=str(exc)[:500])
        await self._save_input(exec_id, node_id, wf_id, built)

        agent = self.agents[step.role]
        rt = self._runtime(task, wf_id, node_id, files=step.file_ids)
        max_cost = Decimal(budget_cost) - used_cost if budget_cost else None
        llm = self.llm.bind(
            budget=Budget(
                max_tokens=max(self.settings.budget_max_tokens - used_tokens, 0),
                max_cost_usd=max_cost,
                max_seconds=float(self.settings.budget_max_seconds),
            ),
            usage_sink=DbUsageSink(
                self.db, owner_id=task.owner_id, workflow_id=wf_id, execution_id=exec_id
            ),
        )
        token = CancellationToken()
        ctx = AgentContext(
            owner_id=task.owner_id,
            task_id=task.id,
            tools=ToolContext(
                self.tools,
                rt,
                allowed=type(agent).allowed_tools,
                approvals=_Approvals(self.db, node_id),
                on_event=_ToolRecorder(self.db, exec_id, self.tools),
            ),
            llm=llm,
            workflow_id=wf_id,
            node_id=node_id,
            cancel=token,
            checkpoints=WorkspaceCheckpoints(rt),
            log_sink=_LogSink(self.db, wf_id, node_id, exec_id),
        )
        run = asyncio.create_task(agent.run(built.model, ctx))
        watcher = asyncio.create_task(self._watch(wf_id, node_id, token, run))
        try:
            async with asyncio.timeout(type(agent).default_timeout_s):
                output = await run
        except ApprovalRequiredError as exc:
            return Outcome("approval", approval=exc, duration=time.monotonic() - started)
        except (CancelledError, asyncio.CancelledError):
            if not token.cancelled:
                raise
            return Outcome("cancelled", message="Cancelled.")
        except TimeoutError:
            return Outcome("retry", error_kind="timeout", message="The step took too long.")
        except BudgetExceededError as exc:
            return Outcome("failed", error_kind="budget", message=str(exc))
        except ProviderError as exc:
            kind = "retry" if exc.retryable else "failed"
            return Outcome(kind, error_kind=f"provider_{exc.kind.value}", message=exc.message[:500])
        except ToolError as exc:
            kind = "retry" if exc.retryable else "failed"
            return Outcome(kind, error_kind=exc.code, message=exc.message[:500])
        except (AgentInputError, ValidationError) as exc:
            return Outcome("failed", error_kind="agent_input", message=str(exc)[:500])
        except Exception as exc:
            log.exception("engine.step_crashed", node_id=str(node_id))
            return Outcome(
                "failed", error_kind="crashed", message=f"Step failed ({type(exc).__name__})."
            )
        finally:
            watcher.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await watcher
        return Outcome(
            "ok",
            output=output.model_dump(mode="json"),
            summary=output.summary,
            output_type=type(output).__name__,
            duration=time.monotonic() - started,
        )

    async def _watch(
        self, wf_id: uuid.UUID, node_id: uuid.UUID, token: CancellationToken, run: asyncio.Task[Any]
    ) -> None:
        """Renews the step's lease and stops the agent if the workflow is cancelled."""
        renew_every = self.config.lease.total_seconds() / 3
        last_renew = time.monotonic()
        while not run.done():
            await asyncio.sleep(self.config.cancel_poll_s)
            async with self.db.system_session() as session, session.begin():
                wf = await session.get(Workflow, wf_id)
                if wf is not None and wf.cancel_requested_at is not None:
                    token.cancel()
                    run.cancel()
                    return
                if time.monotonic() - last_renew >= renew_every:
                    node = await session.get(WorkflowNode, node_id, with_for_update=True)
                    if node is not None and node.lease_owner == self.worker_id:
                        node.lease_expires_at = utcnow() + self.config.lease
                    last_renew = time.monotonic()

    async def _save_input(
        self, exec_id: uuid.UUID, node_id: uuid.UUID, wf_id: uuid.UUID, built: Any
    ) -> None:
        async with self.db.system_session() as session, session.begin():
            execution = await session.get(AgentExecution, exec_id)
            if execution is not None:
                execution.input = built.model.model_dump(mode="json")
            for upstream, what in built.bindings:
                session.add(
                    Handoff(
                        id=uuid7(),
                        workflow_id=wf_id,
                        from_node_id=upstream.node_id,
                        to_node_id=node_id,
                        to_execution_id=exec_id,
                        from_output_id=upstream.output_id,
                        binding={"from": upstream.key, "take": what},
                    )
                )

    # ------------------------------------------------------------------ outcomes

    async def _finish(
        self,
        wf_id: uuid.UUID,
        node_id: uuid.UUID,
        exec_id: uuid.UUID,
        upstream: list[Upstream],
        outcome: Outcome,
    ) -> None:
        async with self.db.system_session() as session, session.begin():
            # Lock order: workflow, task, node (see WorkflowRepository).
            wf = await WorkflowRepository(session).get(wf_id, lock=True)
            if wf is None:  # pragma: no cover
                return
            task = await session.get(Task, wf.task_id, with_for_update=True)
            node = await session.get(WorkflowNode, node_id, with_for_update=True)
            execution = await session.get(AgentExecution, exec_id, with_for_update=True)
            if task is None or node is None or execution is None:  # pragma: no cover
                return
            now = utcnow()
            execution.finished_at = now
            execution.duration_ms = int((now - execution.started_at).total_seconds() * 1000)
            if node.status is not NodeStatus.RUNNING or node.lease_owner != self.worker_id:
                # The reaper gave this step to another worker; our result is discarded.
                execution.status = AttemptStatus.FAILED
                execution.error_kind, execution.error_message = "lease_lost", "Lease expired."
                return
            if wf.status not in ACTIVE_RUN:
                execution.status = AttemptStatus.CANCELLED
                set_node(session, wf, node, NodeStatus.CANCELLED)
                return

            if outcome.kind == "ok":
                await self._complete(session, wf, task, node, execution, outcome)
            elif outcome.kind == "approval":
                await self._suspend(session, wf, task, node, execution, outcome)
            elif outcome.kind == "cancelled":
                execution.status = AttemptStatus.CANCELLED
                set_node(session, wf, node, NodeStatus.CANCELLED)
            elif outcome.kind == "retry" and node.attempts < node.max_attempts:
                execution.status = AttemptStatus.FAILED
                execution.error_kind, execution.error_message = outcome.error_kind, outcome.message
                execution.retryable = True
                backoff = self.config.retry_backoff_s * (2 ** (node.attempts - 1))
                node.next_run_at = now + timedelta(seconds=backoff)
                set_node(
                    session, wf, node, NodeStatus.READY, retry_in_s=backoff, error=outcome.message
                )
            else:
                execution.status = AttemptStatus.FAILED
                execution.error_kind, execution.error_message = outcome.error_kind, outcome.message
                execution.retryable = outcome.kind == "retry"
                set_node(session, wf, node, NodeStatus.FAILED, error=outcome.message)
                await self._fail_workflow(
                    session, wf, task, f"Step {node.key!r} failed: {outcome.message}"
                )

    async def _complete(
        self,
        session: Any,
        wf: Workflow,
        task: Task,
        node: WorkflowNode,
        execution: AgentExecution,
        outcome: Outcome,
    ) -> None:
        assert outcome.output is not None  # noqa: S101 - "ok" outcomes carry output
        out = AgentOutput(
            id=uuid7(),
            execution_id=execution.id,
            node_id=node.id,
            output_type=outcome.output_type,
            payload=outcome.output,
            summary=outcome.summary[:4000],
        )
        session.add(out)
        await session.flush()
        execution.status = AttemptStatus.COMPLETED
        node.output_id = out.id
        set_node(session, wf, node, NodeStatus.COMPLETED, summary=outcome.summary[:500])
        if node.agent_role is AgentRole.VERIFICATION:
            report = VerificationReport(
                id=uuid7(),
                workflow_id=wf.id,
                node_id=node.id,
                execution_id=execution.id,
                status=VerificationStatus(outcome.output["status"]),
                round_no=wf.repair_rounds + 1,
                checks=outcome.output["checks"],
                issues=outcome.output["criteria"],
                retry_recommendation=outcome.output.get("retry_recommendation"),
                limitations=outcome.output.get("limitations", []),
            )
            session.add(report)
            emit(
                session,
                wf,
                "verification",
                {
                    "status": report.status.value,
                    "summary": outcome.summary,
                    "round": report.round_no,
                },
            )
            if report.status is VerificationStatus.FAIL:
                await self._repair(session, wf, report)
        if node.agent_role is AgentRole.REPORT:
            await self._deliver(session, wf, task, out)
            return
        await self._promote(session, wf)

    async def _deliver(self, session: Any, wf: Workflow, task: Task, out: AgentOutput) -> None:
        nodes = await WorkflowRepository(session).nodes(wf.id)
        report_node = next(n for n in nodes if n.id == out.node_id)
        verify_keys = {b["from"] for b in report_node.input_bindings}
        verify = next(
            n for n in nodes if n.key in verify_keys and n.agent_role is AgentRole.VERIFICATION
        )
        report_row = (
            await session.execute(
                select(VerificationReport)
                .where(VerificationReport.node_id == verify.id)
                .order_by(VerificationReport.created_at.desc())
                .limit(1)
            )
        ).scalar_one_or_none()
        status = VerificationStatus(report_row.status) if report_row else None
        passed = status is VerificationStatus.PASS
        result = Result(
            id=uuid7(),
            owner_id=wf.owner_id,
            task_id=task.id,
            workflow_id=wf.id,
            verification_report_id=report_row.id if report_row else None,
            verification_status=status,
            summary=out.summary,
            report=out.payload["document"],
            delivered=passed,
        )
        session.add(result)
        await session.flush()
        markdown: str = out.payload["markdown"]
        key = f"users/{wf.owner_id}/tasks/{task.id}/results/{result.id}/report.md"
        await self.store.put_bytes(key, markdown.encode(), "text/markdown")
        session.add(
            Artifact(
                id=uuid7(),
                owner_id=wf.owner_id,
                task_id=task.id,
                workflow_id=wf.id,
                node_id=out.node_id,
                result_id=result.id,
                kind=ArtifactKind.REPORT_MD,
                storage_key=key,
                filename="report.md",
                content_type="text/markdown",
                size_bytes=len(markdown.encode()),
                sha256=out.payload["markdown_sha256"],
            )
        )
        for section in out.payload["document"]["sections"]:
            for chart_id in section["charts"]:
                chart_key = f"users/{wf.owner_id}/tasks/{task.id}/work/charts/{chart_id}.svg"
                try:
                    svg = b"".join([c async for c in self.store.stream(chart_key)])
                except ObjectNotFoundError:
                    log.warning("result.chart_missing", chart_id=str(chart_id))
                    continue
                session.add(
                    Artifact(
                        id=uuid7(),
                        owner_id=wf.owner_id,
                        task_id=task.id,
                        workflow_id=wf.id,
                        node_id=None,
                        result_id=result.id,
                        kind=ArtifactKind.CHART_SVG,
                        storage_key=chart_key,
                        filename=f"chart-{chart_id}.svg",
                        content_type="image/svg+xml",
                        size_bytes=len(svg),
                        sha256=hashlib.sha256(svg).hexdigest(),
                    )
                )
        emit(session, wf, "result.ready", {"result_id": str(result.id), "delivered": passed})
        if passed:
            formats = list(task.settings.get("export_formats", ["pdf"]))
            for job in enqueue(session, result, formats, on_demand=False):
                emit(session, wf, "export.queued", {"export_id": str(job.id), "format": job.format})
            set_workflow(session, wf, WorkflowStatus.COMPLETED)
            set_task(session, wf, task, TaskStatus.COMPLETED, verified=True)
        else:
            await self._fail_workflow(
                session,
                wf,
                task,
                "The results did not pass verification; the report is kept but not delivered.",
            )

    async def _suspend(
        self,
        session: Any,
        wf: Workflow,
        task: Task,
        node: WorkflowNode,
        execution: AgentExecution,
        outcome: Outcome,
    ) -> None:
        exc = outcome.approval
        assert exc is not None  # noqa: S101
        execution.status = AttemptStatus.SUSPENDED
        node.max_attempts += 1  # waiting for a person doesn't use up the retry budget
        existing = await WorkflowRepository(session).approval_for(node.id, exc.params_hash)
        if existing is None or existing.status is not ApprovalStatus.PENDING:
            tool = self.tools.get(exc.tool)
            risk = tool.risk if tool else ToolRisk.EXTERNAL_WRITE
            approval = ApprovalRequest(
                id=uuid7(),
                owner_id=wf.owner_id,
                task_id=task.id,
                workflow_id=wf.id,
                node_id=node.id,
                kind=ApprovalKind.TOOL_ACTION,
                tool_name=exc.tool,
                action_summary=f"{node.key}: {exc.tool}",
                params_redacted=exc.summary,
                params_hash=exc.params_hash,
                risk_level=RISK_LEVEL.get(risk, RiskLevel.LOW),
                risk_description=RISK_TEXT.get(risk, "Needs your approval."),
                status=ApprovalStatus.PENDING,
                expires_at=utcnow() + self.config.approval_ttl,
            )
            session.add(approval)
            emit(
                session,
                wf,
                "approval.requested",
                {
                    "approval_id": str(approval.id),
                    "kind": "TOOL_ACTION",
                    "tool": exc.tool,
                    "node": node.key,
                },
            )
        set_node(session, wf, node, NodeStatus.WAITING, tool=exc.tool)
        if task.status is TaskStatus.RUNNING:
            set_task(session, wf, task, TaskStatus.WAITING_FOR_APPROVAL)

    async def _fail_workflow(self, session: Any, wf: Workflow, task: Task, reason: str) -> None:
        for other in await WorkflowRepository(session).nodes(wf.id, lock=True):
            if other.status in (NodeStatus.PENDING, NodeStatus.READY, NodeStatus.WAITING):
                set_node(session, wf, other, NodeStatus.CANCELLED)
        await self._close_approvals(session, wf)
        set_workflow(session, wf, WorkflowStatus.FAILED, reason=reason)
        set_task(session, wf, task, TaskStatus.FAILED)

    async def _close_approvals(self, session: Any, wf: Workflow) -> None:
        """A run that ends leaves nothing for a person to decide."""
        closed = (
            await session.execute(
                update(ApprovalRequest)
                .where(
                    ApprovalRequest.workflow_id == wf.id,
                    ApprovalRequest.status == ApprovalStatus.PENDING,
                )
                .values(status=ApprovalStatus.CANCELLED, applied_at=utcnow())
                .returning(ApprovalRequest.id)
            )
        ).scalars()
        for approval_id in closed:
            emit(session, wf, "approval.closed", {"approval_id": str(approval_id)})

    # ------------------------------------------------------------------ repair

    async def _repair(self, session: Any, wf: Workflow, report: VerificationReport) -> bool:
        """After a FAIL: add copies of the flagged steps and everything downstream, with the
        verifier's instructions, and send the workflow back to RUNNING. False when the repair
        budget is used up or nothing matches the recommendation (the report is then written
        and kept, but not delivered)."""
        if wf.repair_rounds >= self.config.max_repair_rounds:
            return False
        rec = report.retry_recommendation or {}
        roles = [AgentRole(r) for r in rec.get("roles", []) if r in AgentRole.__members__]
        repo = WorkflowRepository(session)
        nodes = await repo.nodes(wf.id, lock=True)
        plan = dict(wf.plan or {})
        superseded = set(plan.get("superseded", []))
        graph = [
            GraphNode(n.key, n.agent_role, [b["from"] for b in n.input_bindings]) for n in nodes
        ]
        rp = plan_repair(
            graph,
            current={n.key for n in nodes} - superseded,
            roles=roles,
            instructions=list(rec.get("instructions", [])),
            round_no=wf.repair_rounds + 1,
        )
        if rp is None:
            return False
        by_key = {n.key: n for n in nodes}
        repairs = dict(plan.get("repairs", {}))
        new_ids: dict[str, uuid.UUID] = {}
        for old, new in rp.clones.items():
            src = by_key[old]
            condition = dict(src.condition) if src.condition else None
            if condition:
                condition["node"] = rp.clones.get(condition["node"], condition["node"])
            node = WorkflowNode(
                id=uuid7(),
                workflow_id=wf.id,
                key=new,
                agent_role=src.agent_role,
                objective=src.objective,
                input_bindings=[{"from": d} for d in rp.depends_on[new]],
                tools=list(src.tools),
                condition=condition,
                retry_policy=dict(src.retry_policy),
                timeout_s=src.timeout_s,
                is_system=src.is_system,
                status=NodeStatus.PENDING,
                attempts=0,
                max_attempts=self.config.max_attempts,
                version=1,
            )
            session.add(node)
            new_ids[new] = node.id
            repairs[new] = {
                "of": repairs.get(old, {}).get("of", old),
                "replaces": old,
                "round": rp.round_no,
                "instructions": rp.instructions if old in rp.targets else [],
            }
        await session.flush()  # nodes before edges
        for new, deps in rp.depends_on.items():
            for dep in deps:
                session.add(
                    WorkflowEdge(
                        workflow_id=wf.id,
                        from_node_id=new_ids.get(dep) or by_key[dep].id,
                        to_node_id=new_ids[new],
                    )
                )
        for old in rp.clones:
            if by_key[old].status in (NodeStatus.PENDING, NodeStatus.READY):
                set_node(session, wf, by_key[old], NodeStatus.SKIPPED, reason="superseded")
        plan["repairs"] = repairs
        plan["superseded"] = sorted(superseded | set(rp.clones))
        wf.plan = plan
        wf.repair_rounds = rp.round_no
        set_workflow(session, wf, WorkflowStatus.RUNNING)
        emit(
            session,
            wf,
            "repair.started",
            {
                "round": rp.round_no,
                "targets": rp.targets,
                "steps": list(rp.clones.values()),
                "instructions": rp.instructions,
            },
        )
        return True

    # ------------------------------------------------------------------ approvals

    async def apply_decisions(self) -> bool:
        """Act on approvals the owner decided (or let expire): start an approved plan, cancel
        a rejected one, and send a waiting step back to READY so it runs again with the
        decision in place. Each decision is applied once (``applied_at``)."""
        now = utcnow()
        async with self.db.system_session() as session, session.begin():
            repo = WorkflowRepository(session)
            due = await repo.decisions_to_apply(now)
            for approval_id, workflow_id in due:
                # Lock order: workflow, task, nodes, approvals.
                wf = await repo.get(workflow_id, lock=True)
                task = await session.get(Task, wf.task_id, with_for_update=True) if wf else None
                if wf is None or task is None:  # pragma: no cover
                    continue
                nodes = await repo.nodes(wf.id, lock=True)
                approval = await repo.lock_approval(approval_id)
                if approval is None or approval.applied_at is not None:
                    continue
                if approval.status is ApprovalStatus.PENDING:
                    if approval.expires_at >= now:
                        continue
                    approval.status = ApprovalStatus.EXPIRED
                    emit(session, wf, "approval.expired", {"approval_id": str(approval.id)})
                approval.applied_at = now
                if wf.status in TERMINAL_WORKFLOW_STATES or wf.cancel_requested_at:
                    continue
                if approval.kind is ApprovalKind.PLAN:
                    await self._apply_plan_decision(session, wf, task, approval)
                else:
                    await self._apply_tool_decision(session, wf, task, nodes, approval)
            return bool(due)

    async def _apply_plan_decision(
        self, session: Any, wf: Workflow, task: Task, approval: ApprovalRequest
    ) -> None:
        if wf.status is not WorkflowStatus.PLANNED:
            return
        if approval.status is ApprovalStatus.APPROVED:
            await self._start(session, wf, task)
            return
        comment = await WorkflowRepository(session).decision_comment(approval.id)
        reason = (
            "The plan was rejected."
            if approval.status is ApprovalStatus.REJECTED
            else "The plan was not approved in time."
        ) + (f" Comment: {comment}" if comment else "")
        for node in await WorkflowRepository(session).nodes(wf.id, lock=True):
            if node.status in (NodeStatus.PENDING, NodeStatus.READY, NodeStatus.WAITING):
                set_node(session, wf, node, NodeStatus.CANCELLED)
        await self._close_approvals(session, wf)
        set_workflow(session, wf, WorkflowStatus.CANCELLED, reason=reason)
        set_task(session, wf, task, TaskStatus.CANCELLED)

    async def _apply_tool_decision(
        self,
        session: Any,
        wf: Workflow,
        task: Task,
        nodes: list[WorkflowNode],
        approval: ApprovalRequest,
    ) -> None:
        node = next((n for n in nodes if n.id == approval.node_id), None)
        if node is None or node.status is not NodeStatus.WAITING:
            return
        if await WorkflowRepository(session).pending_approvals(wf.id, node_id=node.id):
            return  # still waiting for another decision on this step
        node.next_run_at = utcnow()
        set_node(session, wf, node, NodeStatus.READY, decision=approval.status.value)
        if task.status is TaskStatus.WAITING_FOR_APPROVAL and not any(
            n.status is NodeStatus.WAITING for n in nodes
        ):
            set_task(session, wf, task, TaskStatus.RUNNING)

    # ------------------------------------------------------------------ recovery, cancel

    async def reap(self) -> bool:
        """Steps whose worker vanished (lease expired) go back to READY, or fail when their
        attempts are used up."""
        now = utcnow()
        async with self.db.system_session() as session, session.begin():
            repo = WorkflowRepository(session)
            expired = await repo.expired_node_ids(now)
            for node_id in expired:
                # Lock order: workflow, task, node; then check the lease is still expired.
                peek = await session.get(WorkflowNode, node_id)
                wf = await repo.get(peek.workflow_id, lock=True) if peek else None
                task = await session.get(Task, wf.task_id, with_for_update=True) if wf else None
                node = await repo.lock_node(node_id) if task else None
                if wf is None or task is None or node is None:
                    continue
                await session.refresh(node)
                if node.status is not NodeStatus.RUNNING or not (
                    node.lease_expires_at and node.lease_expires_at < now
                ):
                    continue
                await session.execute(
                    update(AgentExecution)
                    .where(
                        AgentExecution.node_id == node.id,
                        AgentExecution.status == AttemptStatus.RUNNING,
                    )
                    .values(
                        status=AttemptStatus.FAILED,
                        error_kind="worker_lost",
                        error_message="The worker stopped responding.",
                        finished_at=now,
                    )
                )
                if wf.status not in ACTIVE_RUN:
                    set_node(session, wf, node, NodeStatus.CANCELLED)
                elif node.attempts < node.max_attempts:
                    node.next_run_at = now
                    set_node(session, wf, node, NodeStatus.READY, recovered=True)
                else:
                    set_node(session, wf, node, NodeStatus.FAILED, error="Worker lost repeatedly.")
                    await self._fail_workflow(
                        session, wf, task, f"Step {node.key!r} kept losing its worker."
                    )
            return bool(expired)

    async def process_cancellations(self) -> bool:
        async with self.db.system_session() as session, session.begin():
            repo = WorkflowRepository(session)
            did = False
            for wf in await repo.cancelling():
                task = await session.get(Task, wf.task_id, with_for_update=True)
                nodes = await repo.nodes(wf.id, lock=True)
                for node in nodes:
                    if node.status in (NodeStatus.PENDING, NodeStatus.READY, NodeStatus.WAITING):
                        set_node(session, wf, node, NodeStatus.CANCELLED)
                if any(n.status is NodeStatus.RUNNING for n in nodes):
                    continue  # the running step's watcher stops it; finish on a later tick
                await self._close_approvals(session, wf)
                set_workflow(session, wf, WorkflowStatus.CANCELLED)
                if task is not None and task.status not in (
                    TaskStatus.COMPLETED,
                    TaskStatus.FAILED,
                    TaskStatus.CANCELLED,
                ):
                    set_task(session, wf, task, TaskStatus.CANCELLED)
                did = True
            return did


@dataclass
class Outcome:
    kind: str  # ok | approval | retry | failed | cancelled
    output: dict[str, Any] | None = None
    summary: str = ""
    output_type: str = ""
    error_kind: str | None = None
    message: str = ""
    approval: ApprovalRequiredError | None = None
    duration: float = 0.0


class _Approvals:
    def __init__(self, db: Database, node_id: uuid.UUID) -> None:
        self.db, self.node_id = db, node_id

    async def is_approved(self, tool: str, params_hash: str) -> bool:
        """True if the owner approved this exact call. Raises a non-retryable ToolError if they
        rejected it or let it expire, so the agent goes on without the tool (or fails) instead
        of asking again."""
        async with self.db.system_session() as session:
            approval = await WorkflowRepository(session).approval_for(self.node_id, params_hash)
        if approval is None or approval.tool_name != tool:
            return False
        if approval.status in (ApprovalStatus.REJECTED, ApprovalStatus.EXPIRED):
            word = "declined" if approval.status is ApprovalStatus.REJECTED else "did not approve"
            raise ToolError("approval_rejected", f"The user {word} {tool} for this input.")
        return approval.status is ApprovalStatus.APPROVED


class _ToolRecorder:
    def __init__(
        self, db: Database, exec_id: uuid.UUID, tools: Mapping[str, Tool[Any, Any]]
    ) -> None:
        self.db, self.exec_id, self.tools = db, exec_id, tools

    async def __call__(self, event: ToolCallEvent) -> None:
        tool = self.tools.get(event.tool)
        async with self.db.system_session() as session, session.begin():
            session.add(
                ToolCall(
                    id=uuid7(),
                    execution_id=self.exec_id,
                    tool_name=event.tool[:64],
                    risk=tool.risk if tool else ToolRisk.READ_ONLY,
                    input_redacted=event.input_summary,
                    params_hash=event.params_hash or "",
                    status=event.status,
                    error_message=event.error_message,
                    duration_ms=event.duration_ms,
                )
            )


class _LogSink:
    def __init__(
        self, db: Database, wf_id: uuid.UUID, node_id: uuid.UUID, exec_id: uuid.UUID
    ) -> None:
        self.db, self.wf_id, self.node_id, self.exec_id = db, wf_id, node_id, exec_id

    async def __call__(self, level: LogLevel, message: str, data: dict[str, Any]) -> None:
        async with self.db.system_session() as session, session.begin():
            session.add(
                ExecutionLog(
                    workflow_id=self.wf_id,
                    node_id=self.node_id,
                    execution_id=self.exec_id,
                    level=level,
                    message=message[:4000],
                    data=data,
                )
            )
