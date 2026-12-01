"""The workflow engine end to end against Postgres and storage, with a scripted model.

Covers: planning and the mandatory tail, invalid plans, plan approval gate, dependency order,
parallel steps, conditional skips, retries, approval suspension, cancellation mid-run,
recovery after a worker dies, verification gating delivery, and the event stream.
"""

from __future__ import annotations

import asyncio
import time
from datetime import timedelta
from typing import Any, ClassVar

from pydantic import BaseModel
from sqlalchemy import func, select

from app.agents.base import Agent, AgentContext
from app.agents.contracts import AgentOutputBase
from app.agents.registry import IMPLEMENTED
from app.core.clock import utcnow
from app.core.states import (
    AgentRole,
    ApprovalKind,
    ApprovalStatus,
    AttemptStatus,
    NodeStatus,
    TaskStatus,
    ToolRisk,
    WorkflowStatus,
)
from app.models import (
    AgentExecution,
    ApprovalRequest,
    Artifact,
    Handoff,
    Result,
    ToolCall,
    Workflow,
    WorkflowNode,
)
from app.orchestration.engine import Engine, EngineConfig
from app.tools.base import ToolError
from tests.integration.engine_support import (
    ANALYSIS,
    CHART,
    LOAD,
    VERDICT_FAIL,
    Env,
    MakeEnv,
    Script,
    plan,
)


async def test_full_run_delivers_a_verified_result(engine_env: MakeEnv) -> None:
    env: Env = await engine_env(Script(manager=[plan(LOAD, CHART, ANALYSIS)]))
    wf = await env.run()
    assert wf.status is WorkflowStatus.COMPLETED, wf.failure_reason
    assert (await env.task()).status is TaskStatus.COMPLETED
    nodes = await env.nodes()
    assert {k: n.status for k, n in nodes.items()} == {
        k: NodeStatus.COMPLETED for k in ("load", "chart", "analyse", "verify", "report")
    }
    assert nodes["verify"].is_system and nodes["report"].is_system
    # Dependency order: each step started after its dependencies finished.
    execs = {
        e.node_id: e
        for e in await env.rows(
            AgentExecution, AgentExecution.node_id.in_([n.id for n in nodes.values()])
        )
    }

    def span(key: str) -> tuple[Any, Any]:
        e = execs[nodes[key].id]
        return e.started_at, e.finished_at

    assert span("load")[1] <= span("chart")[0]
    assert span("load")[1] <= span("analyse")[0]
    assert max(span("chart")[1], span("analyse")[1]) <= span("verify")[0]
    assert span("verify")[1] <= span("report")[0]

    (result,) = await env.rows(Result, Result.workflow_id == env.workflow_id)
    assert result.delivered and result.verification_status.value == "PASS"
    kinds = sorted(a.kind.value for a in await env.rows(Artifact, Artifact.result_id == result.id))
    assert kinds == ["CHART_SVG", "REPORT_MD"]
    handoffs = await env.rows(Handoff, Handoff.workflow_id == env.workflow_id)
    assert {(h.binding["from"], h.binding["take"]) for h in handoffs} >= {
        ("load", "computations"),
        ("load", "claims"),
        ("verify", "status"),
    }
    types = [e.type for e in await env.events()]
    assert types[0] == "task.status"
    assert (
        "plan.ready" in types
        and "verification" in types
        and types[-2:] == ["workflow.status", "task.status"]
    )
    assert "result.ready" in types


SPANS: dict[str, tuple[float, float]] = {}


def slow(inner: Agent[Any, Any], delay: float = 0.3, fail_first: int = 0) -> Agent[Any, Any]:
    """Wrap a real agent: wait ``delay`` seconds, fail the first ``fail_first`` runs with a
    retryable error, and record when it ran."""
    calls = 0

    class Slow(type(inner)):  # type: ignore[misc,valid-type]
        async def run(self, inp: BaseModel, ctx: AgentContext) -> AgentOutputBase:
            nonlocal calls
            calls += 1
            start = time.monotonic()
            if calls <= fail_first:
                raise ToolError("timeout", "flaky", retryable=True)
            await asyncio.sleep(delay)
            out = await super().run(inp, ctx)
            SPANS[self.role.value] = (start, time.monotonic())
            return out

    return Slow()


def _agent(role: AgentRole) -> Agent[Any, Any]:
    return next(cls() for cls in IMPLEMENTED if cls.role is role)


async def test_manager_is_given_the_goal_files_and_only_available_agents(
    engine_env: MakeEnv,
) -> None:
    env: Env = await engine_env(Script(manager=[plan(LOAD, CHART, ANALYSIS)]))
    await env.run()
    prompt = next(p for role, p in env.script.prompts if role == "Manager")
    assert "Which regions sell best?" in prompt
    assert "[F1] sales.csv (CSV)" in prompt
    agents = prompt.split("Available agents", 1)[1]
    for role in ("DATA", "VISUALIZATION", "ANALYSIS"):
        assert f"- {role}:" in agents
    # No search key in the test settings, so the Research Agent is not offered. (The Coding
    # Agent stays available without a sandbox; it then reports that code was not run.)
    assert "- RESEARCH:" not in agents
    # Verification and reporting are added by the engine, never planned by the Manager.
    assert "- VERIFICATION:" not in agents and "- REPORT:" not in agents


async def test_independent_steps_run_in_parallel(engine_env: MakeEnv) -> None:
    SPANS.clear()
    agents = {
        AgentRole.VISUALIZATION: slow(_agent(AgentRole.VISUALIZATION)),
        AgentRole.ANALYSIS: slow(_agent(AgentRole.ANALYSIS)),
    }
    env: Env = await engine_env(Script(manager=[plan(LOAD, CHART, ANALYSIS)]), agents=agents)
    wf = await env.run()
    assert wf.status is WorkflowStatus.COMPLETED, wf.failure_reason
    (a0, a1), (v0, v1) = SPANS["ANALYSIS"], SPANS["VISUALIZATION"]
    assert a0 < v1 and v0 < a1  # the two runs overlapped in time


async def test_invalid_plan_is_repaired_once_then_rejected(engine_env: MakeEnv) -> None:
    bad = plan({"key": "x", "role": "ANALYSIS", "objective": "Analyse.", "depends_on": ["nope"]})
    env: Env = await engine_env(Script(manager=[bad, bad]))
    wf = await env.run()
    assert wf.status is WorkflowStatus.FAILED
    assert "unknown steps: nope" in (wf.failure_reason or "")
    assert env.script.calls.count("Manager") == 2
    assert (await env.task()).status is TaskStatus.FAILED

    good = plan(LOAD)
    env2: Env = await engine_env(Script(manager=[bad, good]))
    wf2 = await env2.run()
    assert wf2.status is WorkflowStatus.COMPLETED, wf2.failure_reason
    assert set(await env2.nodes()) == {"load", "verify", "report"}


async def test_plan_approval_holds_the_workflow(engine_env: MakeEnv) -> None:
    env: Env = await engine_env(Script(manager=[plan(LOAD)]), approval=True)
    wf = await env.run()
    assert wf.status is WorkflowStatus.PLANNED
    assert (await env.task()).status is TaskStatus.WAITING_FOR_APPROVAL
    (approval,) = await env.rows(ApprovalRequest, ApprovalRequest.workflow_id == env.workflow_id)
    assert approval.kind is ApprovalKind.PLAN and approval.status is ApprovalStatus.PENDING
    assert all(n.status is NodeStatus.PENDING for n in (await env.nodes()).values())
    # Phase 8 decides approvals; starting the workflow afterwards runs it to the end.
    await env.engine.start_workflow(env.workflow_id)
    wf = await env.run()
    assert wf.status is WorkflowStatus.COMPLETED, wf.failure_reason


async def test_condition_skips_a_step(engine_env: MakeEnv) -> None:
    chart = {**CHART, "condition": {"node": "load", "has": "charts"}}  # DATA makes no charts
    env: Env = await engine_env(Script(manager=[plan(LOAD, chart)]))
    wf = await env.run()
    assert wf.status is WorkflowStatus.COMPLETED, wf.failure_reason
    nodes = await env.nodes()
    assert nodes["chart"].status is NodeStatus.SKIPPED
    assert "Visualization" not in env.script.calls


async def test_retryable_failure_is_retried(engine_env: MakeEnv) -> None:
    flaky = slow(_agent(AgentRole.DATA), delay=0, fail_first=1)
    env: Env = await engine_env(Script(manager=[plan(LOAD)]), agents={AgentRole.DATA: flaky})
    wf = await env.run()
    assert wf.status is WorkflowStatus.COMPLETED, wf.failure_reason
    node = (await env.nodes())["load"]
    attempts = await env.rows(AgentExecution, AgentExecution.node_id == node.id)
    assert sorted(a.status for a in attempts) == [AttemptStatus.COMPLETED, AttemptStatus.FAILED]
    assert node.attempts == 2

    always = slow(_agent(AgentRole.DATA), delay=0, fail_first=99)
    env2: Env = await engine_env(Script(manager=[plan(LOAD)]), agents={AgentRole.DATA: always})
    wf2 = await env2.run()
    assert wf2.status is WorkflowStatus.FAILED
    assert (await env2.nodes())["load"].attempts == 3  # bounded


async def test_verification_fail_blocks_delivery(engine_env: MakeEnv) -> None:
    env: Env = await engine_env(Script(manager=[plan(LOAD)], verdict=VERDICT_FAIL))
    wf = await env.run()
    assert wf.status is WorkflowStatus.FAILED
    assert "did not pass verification" in (wf.failure_reason or "")
    (result,) = await env.rows(Result, Result.workflow_id == env.workflow_id)
    assert not result.delivered


class NeedsApproval(Agent[Any, Any]):
    role: ClassVar[AgentRole] = AgentRole.DATA
    name: ClassVar[str] = "stub"
    description: ClassVar[str] = "stub"
    version: ClassVar[str] = "0"
    allowed_tools: ClassVar[frozenset[str]] = frozenset({"code.execute"})

    async def run(self, inp: BaseModel, ctx: AgentContext) -> AgentOutputBase:
        await ctx.tools.call("code.execute", {"files": {"m.py": "print(1)"}, "entrypoint": "m.py"})
        return AgentOutputBase(summary="ran")  # pragma: no cover - never approved here


async def test_sensitive_tool_suspends_the_step(engine_env: MakeEnv) -> None:
    env: Env = await engine_env(
        Script(manager=[plan(LOAD)]), agents={AgentRole.DATA: NeedsApproval()}
    )
    await env.run()
    node = (await env.nodes())["load"]
    assert node.status is NodeStatus.WAITING
    assert (await env.task()).status is TaskStatus.WAITING_FOR_APPROVAL
    (approval,) = await env.rows(ApprovalRequest, ApprovalRequest.node_id == node.id)
    assert approval.kind is ApprovalKind.TOOL_ACTION and approval.tool_name == "code.execute"
    assert approval.params_redacted["entrypoint"] == "m.py"
    (attempt,) = await env.rows(AgentExecution, AgentExecution.node_id == node.id)
    assert attempt.status is AttemptStatus.SUSPENDED
    (call,) = await env.rows(ToolCall, ToolCall.execution_id == attempt.id)
    assert call.status == "approval_required" and call.risk is ToolRisk.CODE_EXECUTION
    # Ticking again does nothing until a person decides (Phase 8).
    await env.engine.tick()
    assert (await env.nodes())["load"].status is NodeStatus.WAITING


async def test_cancel_stops_a_running_step(engine_env: MakeEnv) -> None:
    env: Env = await engine_env(
        Script(manager=[plan(LOAD)]),
        agents={AgentRole.DATA: slow(_agent(AgentRole.DATA), delay=30)},
        config=EngineConfig(retry_backoff_s=0, cancel_poll_s=0.05),
    )
    await env.engine.plan_one()

    async def cancel_soon() -> None:
        await asyncio.sleep(0.3)
        async with env.db.system_session() as s, s.begin():
            wf = await s.get(Workflow, env.workflow_id)
            assert wf is not None
            wf.cancel_requested_at = utcnow()

    started = time.monotonic()
    await asyncio.gather(env.engine.run_one(), cancel_soon())
    assert time.monotonic() - started < 5  # stopped long before the 30 s step would end
    await env.engine.tick()
    assert (await env.workflow()).status is WorkflowStatus.CANCELLED
    assert (await env.task()).status is TaskStatus.CANCELLED
    nodes = await env.nodes()
    assert nodes["load"].status is NodeStatus.CANCELLED
    assert nodes["report"].status is NodeStatus.CANCELLED


async def test_lost_worker_is_recovered(engine_env: MakeEnv) -> None:
    env: Env = await engine_env(Script(manager=[plan(LOAD)]))
    await env.engine.plan_one()
    # Worker A claims the step and dies: the attempt stays RUNNING, the lease runs out.
    async with env.db.system_session() as s, s.begin():
        node = (
            await s.execute(select(WorkflowNode).where(WorkflowNode.key == "load"))
        ).scalar_one()
        node.status = NodeStatus.RUNNING
        node.attempts = 1
        node.lease_owner = "worker-dead"
        node.lease_expires_at = utcnow() - timedelta(seconds=1)
        s.add(
            AgentExecution(
                node_id=node.id,
                attempt_no=1,
                agent_role=AgentRole.DATA,
                agent_version="1",
                status=AttemptStatus.RUNNING,
                input={},
                worker_id="worker-dead",
                started_at=utcnow(),
            )
        )
    env.engine.worker_id = "worker-b"
    wf = await env.run()
    assert wf.status is WorkflowStatus.COMPLETED, wf.failure_reason
    node = (await env.nodes())["load"]
    attempts = sorted(
        await env.rows(AgentExecution, AgentExecution.node_id == node.id),
        key=lambda a: a.attempt_no,
    )
    assert [(a.status, a.error_kind) for a in attempts] == [
        (AttemptStatus.FAILED, "worker_lost"),
        (AttemptStatus.COMPLETED, None),
    ]
    assert attempts[1].worker_id == "worker-b"


async def test_two_workers_never_take_the_same_step(engine_env: MakeEnv) -> None:
    env: Env = await engine_env(Script(manager=[plan(LOAD, CHART, ANALYSIS)]))
    other = Engine(
        db=env.db,
        store=env.engine.store,
        settings=env.settings,
        llm=env.engine.llm,
        config=env.engine.config,
        worker_id="worker-b",
        scratch_root=env.engine.scratch_root,
        agents=env.engine.agents,
    )
    for _ in range(40):
        await asyncio.gather(env.engine.tick(), other.tick())
        if (await env.workflow()).status is WorkflowStatus.COMPLETED:
            break
    assert (await env.workflow()).status is WorkflowStatus.COMPLETED
    nodes = await env.nodes()
    async with env.db.system_session() as s:
        counts = dict(
            (
                await s.execute(
                    select(AgentExecution.node_id, func.count())
                    .where(AgentExecution.node_id.in_([n.id for n in nodes.values()]))
                    .group_by(AgentExecution.node_id)
                )
            ).all()
        )
    assert all(c == 1 for c in counts.values()), counts
