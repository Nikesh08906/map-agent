"""Cross-user isolation harness (spec E2E #15: user A cannot access user B's data).

Every route that takes an id of a user-owned resource MUST have a case in ``CASES`` below.
``test_every_owned_resource_route_is_covered`` fails when a new route is added without one,
so the harness grows with the API. Foreign resources must answer 404 (never 403), so that
their existence is not revealed.
"""

from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import timedelta

import pytest

from app.core.clock import utcnow
from app.core.states import ApprovalKind, ApprovalStatus, ArtifactKind, ExportStatus, RiskLevel
from app.db.session import Database
from app.main import create_app
from app.models import ApprovalRequest, Artifact, Export, Result
from app.storage.base import ObjectStore
from tests.conftest import Account, SignUp, upload


@dataclass(frozen=True)
class Case:
    method: str
    route: str  # path template exactly as registered
    make_url: Callable[[Account], Awaitable[str]]  # creates A's resource, returns concrete URL
    json: dict[str, object] | None = None


async def _session_url(owner: Account) -> str:
    r = await owner.client.get("/api/v1/auth/sessions", headers=owner.auth)
    return f"/api/v1/auth/sessions/{r.json()[0]['id']}"


async def _file_url(owner: Account) -> str:
    r = await upload(owner, "private.txt", b"owner's secret notes")
    return f"/api/v1/files/{r.json()['id']}"


async def _file_content_url(owner: Account) -> str:
    return f"{await _file_url(owner)}/content"


async def _task_url(owner: Account) -> str:
    r = await owner.client.post(
        "/api/v1/tasks", headers=owner.auth, json={"goal": "Summarise my private quarterly numbers"}
    )
    return f"/api/v1/tasks/{r.json()['id']}"


async def _workflow_url(owner: Account) -> str:
    r = await owner.client.post(
        "/api/v1/tasks", headers=owner.auth, json={"goal": "Summarise my private quarterly numbers"}
    )
    return f"/api/v1/workflows/{r.json()['current_workflow']['id']}"


async def _workflow_events_url(owner: Account) -> str:
    return f"{await _workflow_url(owner)}/events"


async def _workflow_stream_url(owner: Account) -> str:
    return f"{await _workflow_url(owner)}/events/stream"


async def _task_cancel_url(owner: Account) -> str:
    return f"{await _task_url(owner)}/cancel"


async def _approval_url(owner: Account) -> str:
    r = await owner.client.post(
        "/api/v1/tasks", headers=owner.auth, json={"goal": "Summarise my private quarterly numbers"}
    )
    task = r.json()
    db: Database = owner.app.state.db
    async with db.system_session() as s, s.begin():
        approval = ApprovalRequest(
            owner_id=uuid.UUID(owner.user_id),
            task_id=uuid.UUID(task["id"]),
            workflow_id=uuid.UUID(task["current_workflow"]["id"]),
            kind=ApprovalKind.PLAN,
            action_summary="Run a plan of 3 steps.",
            params_redacted={"steps": ["a", "verify", "report"]},
            params_hash="0" * 64,
            risk_level=RiskLevel.LOW,
            risk_description="Starts the agents in this plan.",
            status=ApprovalStatus.PENDING,
            expires_at=utcnow() + timedelta(days=1),
        )
        s.add(approval)
    return f"/api/v1/approvals/{approval.id}"


async def _approval_decision_url(owner: Account) -> str:
    return f"{await _approval_url(owner)}/decision"


async def _owned_result(owner: Account) -> dict[str, str]:
    """A task of the owner's with a result, a stored file and an export job."""
    r = await owner.client.post(
        "/api/v1/tasks", headers=owner.auth, json={"goal": "Summarise my private quarterly numbers"}
    )
    task = r.json()
    db: Database = owner.app.state.db
    store: ObjectStore = owner.app.state.object_store
    owner_id, task_id = uuid.UUID(owner.user_id), uuid.UUID(task["id"])
    async with db.system_session() as s, s.begin():
        result = Result(
            owner_id=owner_id,
            task_id=task_id,
            workflow_id=uuid.UUID(task["current_workflow"]["id"]),
            summary="Private summary.",
            report={"title": "Private"},
            delivered=False,
        )
        s.add(result)
        await s.flush()
        key = f"users/{owner_id}/tasks/{task_id}/results/{result.id}/report.md"
        await store.put_bytes(key, b"# Private", "text/markdown")
        artifact = Artifact(
            owner_id=owner_id,
            task_id=task_id,
            workflow_id=result.workflow_id,
            result_id=result.id,
            kind=ArtifactKind.REPORT_MD,
            storage_key=key,
            filename="report.md",
            content_type="text/markdown",
            size_bytes=9,
            sha256="0" * 64,
        )
        export = Export(
            owner_id=owner_id,
            task_id=task_id,
            result_id=result.id,
            format="pdf",
            status=ExportStatus.PENDING,
            on_demand=True,
            attempts=0,
            artifact_ids=[],
        )
        s.add_all([artifact, export])
    return {
        "task": f"/api/v1/tasks/{task_id}",
        "result": f"/api/v1/results/{result.id}",
        "artifact": f"/api/v1/artifacts/{artifact.id}",
        "export": f"/api/v1/exports/{export.id}",
    }


def _from_result(kind: str, suffix: str = "") -> Callable[[Account], Awaitable[str]]:
    async def make(owner: Account) -> str:
        return (await _owned_result(owner))[kind] + suffix

    return make


CASES: list[Case] = [
    Case("DELETE", "/api/v1/auth/sessions/{session_id}", _session_url),
    Case("GET", "/api/v1/files/{file_id}", _file_url),
    Case("GET", "/api/v1/files/{file_id}/content", _file_content_url),
    Case("DELETE", "/api/v1/files/{file_id}", _file_url),
    Case("GET", "/api/v1/tasks/{task_id}", _task_url),
    Case("DELETE", "/api/v1/tasks/{task_id}", _task_url),
    Case("POST", "/api/v1/tasks/{task_id}/cancel", _task_cancel_url),
    Case("GET", "/api/v1/workflows/{workflow_id}", _workflow_url),
    Case("GET", "/api/v1/workflows/{workflow_id}/events", _workflow_events_url),
    Case("GET", "/api/v1/workflows/{workflow_id}/events/stream", _workflow_stream_url),
    Case("GET", "/api/v1/approvals/{approval_id}", _approval_url),
    Case(
        "POST",
        "/api/v1/approvals/{approval_id}/decision",
        _approval_decision_url,
        json={"decision": "APPROVE"},
    ),
    Case("GET", "/api/v1/results/{result_id}", _from_result("result")),
    Case("GET", "/api/v1/artifacts/{artifact_id}", _from_result("artifact")),
    Case("GET", "/api/v1/artifacts/{artifact_id}/download", _from_result("artifact", "/download")),
    Case("GET", "/api/v1/exports/{export_id}", _from_result("export")),
    Case("GET", "/api/v1/tasks/{task_id}/result", _from_result("task", "/result")),
    Case("GET", "/api/v1/tasks/{task_id}/workflows", _from_result("task", "/workflows")),
    Case("POST", "/api/v1/tasks/{task_id}/rerun", _from_result("task", "/rerun")),
]

# Routes with path parameters that are not user-owned resources.
EXEMPT: set[tuple[str, str]] = set()


def test_every_owned_resource_route_is_covered() -> None:
    # The OpenAPI document lists every mounted route, however routers are nested.
    paths = create_app().openapi()["paths"]
    parametrised = {
        (method.upper(), path)
        for path, operations in paths.items()
        if "{" in path
        for method in operations
    }
    assert parametrised, "no parametrised routes found; the discovery logic is broken"
    covered = {(c.method, c.route) for c in CASES} | EXEMPT
    missing = parametrised - covered
    assert not missing, f"Add isolation cases for: {sorted(missing)}"


@pytest.mark.parametrize("case", CASES, ids=lambda c: f"{c.method} {c.route}")
async def test_other_users_resources_are_invisible(case: Case, sign_up: SignUp) -> None:
    owner = await sign_up("owner@example.com", name="Owner")
    intruder = await sign_up("intruder@example.com", name="Intruder")
    url = await case.make_url(owner)

    response = await intruder.client.request(
        case.method, url, headers=intruder.auth, json=case.json
    )
    assert response.status_code == 404, response.text
    assert response.json()["code"] == "not_found"

    # The owner's resource is untouched and still reachable by the owner.
    if case.method == "DELETE" and "/sessions/" not in url:
        assert (await owner.client.get(url, headers=owner.auth)).status_code == 200
    if url.endswith("/cancel"):  # the owner's run was not cancelled
        task = await owner.client.get(url.removesuffix("/cancel"), headers=owner.auth)
        wf_id = task.json()["current_workflow"]["id"]
        wf = await owner.client.get(f"/api/v1/workflows/{wf_id}", headers=owner.auth)
        assert wf.json()["cancel_requested"] is False
    if url.endswith(("/result", "/workflows", "/download")) or "/results/" in url:
        # The owner still reaches it.
        assert (await owner.client.get(url, headers=owner.auth)).status_code == 200
    if url.endswith("/rerun"):  # no new version was started
        task = await owner.client.get(url.removesuffix("/rerun"), headers=owner.auth)
        assert task.json()["current_workflow"]["version_no"] == 1
    if url.endswith("/decision"):  # still undecided
        approval = await owner.client.get(url.removesuffix("/decision"), headers=owner.auth)
        assert approval.json()["status"] == "PENDING"
    still_there = await owner.client.get("/api/v1/auth/sessions", headers=owner.auth)
    assert len(still_there.json()) >= 1


async def test_session_lists_are_per_user(sign_up: SignUp) -> None:
    a = await sign_up("a@example.com")
    b = await sign_up("b@example.com")
    a_ids = {s["id"] for s in (await a.client.get("/api/v1/auth/sessions", headers=a.auth)).json()}
    b_ids = {s["id"] for s in (await b.client.get("/api/v1/auth/sessions", headers=b.auth)).json()}
    assert a_ids and b_ids and not (a_ids & b_ids)


async def test_lists_never_include_other_users_data(sign_up: SignUp) -> None:
    a = await sign_up("a@example.com")
    b = await sign_up("b@example.com")
    await upload(a, "a-only.txt", b"a")
    await a.client.post("/api/v1/tasks", headers=a.auth, json={"goal": "A's private analysis"})
    for path in ["/api/v1/files", "/api/v1/tasks"]:
        assert (await b.client.get(path, headers=b.auth)).json()["items"] == []
        assert len((await a.client.get(path, headers=a.auth)).json()["items"]) == 1


async def test_cannot_attach_another_users_file_to_a_task(sign_up: SignUp) -> None:
    a = await sign_up("a@example.com")
    b = await sign_up("b@example.com")
    file_id = (await upload(a, "a.txt", b"a")).json()["id"]
    r = await b.client.post(
        "/api/v1/tasks",
        headers=b.auth,
        json={"goal": "Use someone else's file", "file_ids": [file_id]},
    )
    assert r.status_code == 404
