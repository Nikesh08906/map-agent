"""Workflow read API, event replay over JSON and SSE, and cancellation."""

from __future__ import annotations

import json
import uuid

from app.core.states import ApprovalStatus, TaskStatus, WorkflowStatus
from app.models import ApprovalRequest
from tests.conftest import SignUp
from tests.integration.engine_support import CHART, LOAD, Env, MakeEnv, Script, plan


def _parse_sse(body: str) -> list[dict[str, str]]:
    events = []
    for block in body.strip().split("\n\n"):
        fields: dict[str, str] = {}
        for line in block.splitlines():
            if line.startswith(":"):
                continue
            key, _, value = line.partition(": ")
            fields[key] = value
        events.append(fields)
    return events


async def test_workflow_view_and_events(engine_env: MakeEnv, sign_up: SignUp) -> None:
    env: Env = await engine_env(Script(manager=[plan(LOAD, CHART)]))
    wf = await env.run()
    assert wf.status is WorkflowStatus.COMPLETED, wf.failure_reason
    c, auth = env.account.client, env.account.auth

    r = await c.get(f"/api/v1/workflows/{env.workflow_id}", headers=auth)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "COMPLETED" and body["domain"] == "ECOMMERCE"
    assert body["criteria"] == ["Revenue by region is computed."]
    nodes = {n["key"]: n for n in body["nodes"]}
    assert set(nodes) == {"load", "chart", "verify", "report"}
    assert nodes["chart"]["depends_on"] == ["load"]
    assert nodes["report"]["depends_on"] == ["verify"] and nodes["report"]["is_system"]
    assert all(n["status"] == "COMPLETED" for n in nodes.values())

    # JSON paging: two pages, then nothing new and finished.
    r = await c.get(f"/api/v1/workflows/{env.workflow_id}/events?limit=5", headers=auth)
    page = r.json()
    assert len(page["items"]) == 5 and not page["finished"]
    ids = [e["id"] for e in page["items"]]
    assert ids == sorted(ids)
    r = await c.get(
        f"/api/v1/workflows/{env.workflow_id}/events?after={page['last_id']}&limit=500",
        headers=auth,
    )
    rest = r.json()
    assert rest["finished"] and rest["items"][0]["id"] > page["last_id"]
    total = len(page["items"]) + len(rest["items"])
    assert total == len(await env.events())

    # SSE: all events with ids, then an end marker; Last-Event-ID resumes after that id.
    r = await c.get(f"/api/v1/workflows/{env.workflow_id}/events/stream", headers=auth)
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/event-stream")
    frames = _parse_sse(r.text)
    assert frames[0] == {"retry": "2000"} and frames[-1]["event"] == "end"
    data = [f for f in frames[1:-1]]
    assert len(data) == total
    assert json.loads(data[0]["data"])["type"] == data[0]["event"]
    resume_from = data[3]["id"]
    r = await c.get(
        f"/api/v1/workflows/{env.workflow_id}/events/stream",
        headers={**auth, "Last-Event-ID": resume_from},
    )
    resumed = _parse_sse(r.text)[1:-1]
    assert [f["id"] for f in resumed] == [f["id"] for f in data[4:]]

    # Another user sees nothing.
    other = await sign_up(email="mallory@example.com")
    for path in ("", "/events", "/events/stream"):
        r = await other.client.get(f"/api/v1/workflows/{env.workflow_id}{path}", headers=other.auth)
        assert r.status_code == 404, path
    r = await other.client.post(f"/api/v1/tasks/{env.task_id}/cancel", headers=other.auth)
    assert r.status_code == 404


async def test_cancel_a_waiting_task(engine_env: MakeEnv) -> None:
    env: Env = await engine_env(Script(manager=[plan(LOAD)]), approval=True)
    await env.run()
    assert (await env.task()).status is TaskStatus.WAITING_FOR_APPROVAL
    c, auth = env.account.client, env.account.auth
    r = await c.post(f"/api/v1/tasks/{env.task_id}/cancel", headers=auth)
    assert r.status_code == 202, r.text
    r = await c.get(f"/api/v1/workflows/{env.workflow_id}", headers=auth)
    assert r.json()["cancel_requested"] is True

    await env.engine.tick()
    assert (await env.workflow()).status is WorkflowStatus.CANCELLED
    assert (await env.task()).status is TaskStatus.CANCELLED
    (approval,) = await env.rows(ApprovalRequest, ApprovalRequest.workflow_id == env.workflow_id)
    assert approval.status is not ApprovalStatus.PENDING
    types = [e.type for e in await env.events()]
    assert "cancel.requested" in types

    r = await c.post(f"/api/v1/tasks/{env.task_id}/cancel", headers=auth)
    assert r.status_code == 409
    r = await c.post(f"/api/v1/tasks/{uuid.uuid4()}/cancel", headers=auth)
    assert r.status_code == 404
