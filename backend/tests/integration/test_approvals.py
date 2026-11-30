"""Phase 8: deciding approvals through the API, the engine applying them, and repair rounds
after a failed verification."""

from __future__ import annotations

from datetime import timedelta
from typing import Any, ClassVar

from pydantic import BaseModel
from sqlalchemy import update

from app.agents.base import AgentContext
from app.agents.data.agent import DataAgent, DataAgentInput, DataAgentOutput
from app.core.clock import utcnow
from app.core.states import (
    ApprovalKind,
    ApprovalStatus,
    NodeStatus,
    TaskStatus,
    ToolRisk,
    WorkflowStatus,
)
from app.models import ApprovalDecision, ApprovalRequest, AuditLog, Result, ToolCall
from app.tools.base import Tool, ToolError, ToolRuntime
from tests.conftest import SignUp
from tests.integration.engine_support import (
    CHART,
    LOAD,
    VERDICT_FAIL,
    VERDICT_PASS,
    Env,
    MakeEnv,
    Script,
    plan,
)


class NoteIn(BaseModel):
    text: str


class NoteOut(BaseModel):
    stored: bool


class SendNote(Tool[NoteIn, NoteOut]):
    """Stands in for any tool that needs a person's approval."""

    name: ClassVar[str] = "test.send_note"
    description: ClassVar[str] = "Sends a note outside MAP."
    risk: ClassVar[ToolRisk] = ToolRisk.EXTERNAL_WRITE
    requires_approval: ClassVar[bool] = True
    input_model = NoteIn
    output_model = NoteOut
    runs: ClassVar[list[str]] = []

    async def run(self, inp: NoteIn, rt: ToolRuntime) -> NoteOut:
        SendNote.runs.append(inp.text)
        return NoteOut(stored=True)


class NotingData(DataAgent):
    """The real Data agent, which first wants to send a note (needs approval). With
    ``tolerate`` it carries on when the note is declined; otherwise the step fails."""

    allowed_tools: ClassVar[frozenset[str]] = DataAgent.allowed_tools | {"test.send_note"}
    tolerate: ClassVar[bool] = False

    async def run(self, inp: DataAgentInput, ctx: AgentContext) -> DataAgentOutput:
        try:
            await ctx.tools.call("test.send_note", {"text": "Starting the analysis."})
        except ToolError:
            if not type(self).tolerate:
                raise
        return await super().run(inp, ctx)


class TolerantData(NotingData):
    tolerate: ClassVar[bool] = True


async def _pending(env: Env, kind: ApprovalKind) -> dict[str, Any]:
    r = await env.account.client.get("/api/v1/approvals?status=PENDING", headers=env.account.auth)
    assert r.status_code == 200, r.text
    (item,) = [a for a in r.json()["items"] if a["kind"] == kind.value]
    return item


async def _decide(env: Env, approval_id: str, decision: str, comment: str | None = None) -> Any:
    return await env.account.client.post(
        f"/api/v1/approvals/{approval_id}/decision",
        headers=env.account.auth,
        json={"decision": decision, **({"comment": comment} if comment else {})},
    )


async def test_approving_the_plan_runs_it(engine_env: MakeEnv, sign_up: SignUp) -> None:
    env: Env = await engine_env(Script(manager=[plan(LOAD, CHART)]), approval=True)
    await env.run()
    assert (await env.task()).status is TaskStatus.WAITING_FOR_APPROVAL
    item = await _pending(env, ApprovalKind.PLAN)
    assert item["params"] == {"steps": ["load", "chart", "verify", "report"]}
    assert item["decision"] is None

    # Someone else can neither see nor decide it.
    other = await sign_up(email="eve@example.com")
    r = await other.client.post(
        f"/api/v1/approvals/{item['id']}/decision", headers=other.auth, json={"decision": "APPROVE"}
    )
    assert r.status_code == 404
    assert (await other.client.get("/api/v1/approvals", headers=other.auth)).json()["items"] == []

    r = await _decide(env, item["id"], "APPROVE", "Looks right.")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "APPROVED"
    assert body["decision"]["decision"] == "APPROVE"
    assert body["decision"]["comment"] == "Looks right."
    assert (await _decide(env, item["id"], "REJECT")).status_code == 409  # decided once

    wf = await env.run()
    assert wf.status is WorkflowStatus.COMPLETED, wf.failure_reason
    (approval,) = await env.rows(ApprovalRequest, ApprovalRequest.workflow_id == env.workflow_id)
    assert approval.applied_at is not None
    (decision,) = await env.rows(ApprovalDecision, ApprovalDecision.request_id == approval.id)
    assert str(decision.decided_by) == env.account.user_id
    audit = await env.rows(AuditLog, AuditLog.action == "approval.approve")
    assert [a.target_id for a in audit] == [str(approval.id)]
    types = [e.type for e in await env.events()]
    assert types.index("approval.requested") < types.index("approval.decided")
    assert types.index("approval.decided") < types.index("result.ready")


async def test_rejecting_the_plan_cancels_the_run(engine_env: MakeEnv) -> None:
    env: Env = await engine_env(Script(manager=[plan(LOAD)]), approval=True)
    await env.run()
    item = await _pending(env, ApprovalKind.PLAN)
    assert (await _decide(env, item["id"], "REJECT", "Use the 2025 file.")).status_code == 200
    await env.engine.tick()
    wf = await env.workflow()
    assert wf.status is WorkflowStatus.CANCELLED
    assert wf.failure_reason == "The plan was rejected. Comment: Use the 2025 file."
    assert (await env.task()).status is TaskStatus.CANCELLED
    assert all(n.status is NodeStatus.CANCELLED for n in (await env.nodes()).values())
    assert env.script.calls.count("Data") == 0


async def test_expired_plan_approval_cancels_the_run(engine_env: MakeEnv) -> None:
    env: Env = await engine_env(Script(manager=[plan(LOAD)]), approval=True)
    await env.run()
    async with env.db.system_session() as s, s.begin():
        await s.execute(
            update(ApprovalRequest)
            .where(ApprovalRequest.workflow_id == env.workflow_id)
            .values(expires_at=utcnow() - timedelta(seconds=1))
        )
    item_id = (await env.rows(ApprovalRequest))[0].id
    assert (await _decide(env, str(item_id), "APPROVE")).status_code == 409  # too late
    await env.engine.tick()
    (approval,) = await env.rows(ApprovalRequest, ApprovalRequest.id == item_id)
    assert approval.status is ApprovalStatus.EXPIRED
    wf = await env.workflow()
    assert wf.status is WorkflowStatus.CANCELLED
    assert wf.failure_reason == "The plan was not approved in time."


async def test_approved_tool_runs_after_resume(engine_env: MakeEnv) -> None:
    SendNote.runs.clear()
    env: Env = await engine_env(
        Script(manager=[plan(LOAD)]),
        agents={NotingData.role: NotingData()},
        tools={"test.send_note": SendNote()},
    )
    await env.run()
    node = (await env.nodes())["load"]
    assert node.status is NodeStatus.WAITING and SendNote.runs == []
    item = await _pending(env, ApprovalKind.TOOL_ACTION)
    assert item["tool_name"] == "test.send_note"
    assert item["params"] == {"text": "Starting the analysis."}
    assert item["risk_level"] == "HIGH"
    assert (await _decide(env, item["id"], "APPROVE")).status_code == 200

    wf = await env.run()
    assert wf.status is WorkflowStatus.COMPLETED, wf.failure_reason
    assert SendNote.runs == ["Starting the analysis."]  # exactly once, after approval
    calls = await env.rows(ToolCall, ToolCall.tool_name == "test.send_note")
    assert sorted(c.status for c in calls) == ["approval_required", "ok"]
    # Waiting did not use up the step's retry budget.
    node = (await env.nodes())["load"]
    assert node.attempts == 2 and node.max_attempts == 4


async def test_rejected_tool_is_denied(engine_env: MakeEnv) -> None:
    SendNote.runs.clear()
    # An agent that cannot do without the tool: the step and the run fail, with the reason.
    env: Env = await engine_env(
        Script(manager=[plan(LOAD)]),
        agents={NotingData.role: NotingData()},
        tools={"test.send_note": SendNote()},
    )
    await env.run()
    item = await _pending(env, ApprovalKind.TOOL_ACTION)
    assert (await _decide(env, item["id"], "REJECT")).status_code == 200
    wf = await env.run()
    assert wf.status is WorkflowStatus.FAILED
    assert "The user declined test.send_note" in (wf.failure_reason or "")
    assert SendNote.runs == []
    calls = await env.rows(ToolCall, ToolCall.tool_name == "test.send_note")
    assert sorted(c.status for c in calls) == ["approval_required", "denied"]

    # An agent that copes: it goes on without the tool and the run completes. It is not
    # asked again for the same input.
    env2: Env = await engine_env(
        Script(manager=[plan(LOAD)]),
        agents={TolerantData.role: TolerantData()},
        tools={"test.send_note": SendNote()},
    )
    await env2.run()
    item = await _pending(env2, ApprovalKind.TOOL_ACTION)
    assert (await _decide(env2, item["id"], "REJECT")).status_code == 200
    wf2 = await env2.run()
    assert wf2.status is WorkflowStatus.COMPLETED, wf2.failure_reason
    assert (
        len(await env2.rows(ApprovalRequest, ApprovalRequest.workflow_id == env2.workflow_id)) == 1
    )
    assert SendNote.runs == []


async def test_failed_verification_is_repaired(engine_env: MakeEnv) -> None:
    env: Env = await engine_env(
        Script(manager=[plan(LOAD, CHART)], verdict=[VERDICT_FAIL, VERDICT_PASS])
    )
    wf = await env.run()
    assert wf.status is WorkflowStatus.COMPLETED, wf.failure_reason
    assert wf.repair_rounds == 1
    nodes = await env.nodes()
    assert {k: n.status for k, n in nodes.items()} == {
        "load": NodeStatus.COMPLETED,
        "chart": NodeStatus.COMPLETED,
        "verify": NodeStatus.COMPLETED,  # the FAIL, kept for the record
        "report": NodeStatus.SKIPPED,  # superseded before it ran
        "load_r1": NodeStatus.COMPLETED,
        "chart_r1": NodeStatus.COMPLETED,
        "verify_r1": NodeStatus.COMPLETED,
        "report_r1": NodeStatus.COMPLETED,
    }
    # The redone step was told what to fix.
    data_prompts = [p for role, p in env.script.prompts if role == "Data"]
    assert len(data_prompts) == 2
    assert "did not pass verification" not in data_prompts[0]
    assert "did not pass verification" in data_prompts[1] and "Missing." in data_prompts[1]
    (result,) = await env.rows(Result, Result.workflow_id == env.workflow_id)
    assert result.delivered
    events = await env.events()
    (repair,) = [e for e in events if e.type == "repair.started"]
    assert repair.payload["targets"] == ["load"] and repair.payload["round"] == 1

    r = await env.account.client.get(
        f"/api/v1/workflows/{env.workflow_id}", headers=env.account.auth
    )
    view = {n["key"]: n for n in r.json()["nodes"]}
    assert view["verify"]["superseded"] and not view["verify_r1"]["superseded"]
    assert view["chart_r1"]["depends_on"] == ["load_r1"]
    assert view["load_r1"]["repair_round"] == 1 and r.json()["repair_rounds"] == 1


async def test_repairs_are_bounded(engine_env: MakeEnv) -> None:
    env: Env = await engine_env(Script(manager=[plan(LOAD)], verdict=VERDICT_FAIL))
    wf = await env.run(max_ticks=80)
    assert wf.status is WorkflowStatus.FAILED
    assert wf.repair_rounds == 2
    assert env.script.calls.count("Verification") == 3
    assert env.script.calls.count("Report") == 1  # only the last round writes a report
    (result,) = await env.rows(Result, Result.workflow_id == env.workflow_id)
    assert not result.delivered
