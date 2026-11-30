"""Phase 9: results, exports (PDF, DOCX, CSV, JSON), downloads, retention, history, re-run."""

from __future__ import annotations

import csv
import hashlib
import io
import json
from datetime import timedelta
from typing import Any

from docx import Document
from pypdf import PdfReader
from sqlalchemy import update

from app.core.clock import utcnow
from app.core.states import ExportStatus, TaskStatus, WorkflowStatus
from app.models import Artifact, Export
from tests.conftest import SignUp
from tests.integration.engine_support import (
    CHART,
    LOAD,
    VERDICT_FAIL,
    Env,
    MakeEnv,
    Script,
    plan,
)


async def _drain_exports(env: Env) -> None:
    assert env.engine.exports is not None
    for _ in range(20):
        if not await env.engine.exports.run_one():
            return


async def _get(env: Env, path: str, **kw: Any) -> Any:
    return await env.account.client.get(path, headers=env.account.auth, **kw)


async def test_delivered_result_with_every_export(engine_env: MakeEnv) -> None:
    env: Env = await engine_env(
        Script(manager=[plan(LOAD, CHART)]), formats=["pdf", "docx", "csv", "json"]
    )
    wf = await env.run()
    assert wf.status is WorkflowStatus.COMPLETED, wf.failure_reason
    await _drain_exports(env)

    r = await _get(env, f"/api/v1/tasks/{env.task_id}/result")
    assert r.status_code == 200, r.text
    result = r.json()
    assert result["delivered"] and result["verification"]["status"] == "PASS"
    assert result["verification"]["round"] == 1 and result["verification"]["criteria"]
    assert result["report"]["title"] == "Sales"
    assert sorted(e["format"] for e in result["exports"]) == ["csv", "docx", "json", "pdf"]
    assert all(e["status"] == "DONE" and not e["on_demand"] for e in result["exports"])
    kinds = sorted(a["kind"] for a in result["artifacts"])
    assert kinds[:2] == ["CHART_SVG", "DATASET_CSV"]
    assert {"DATASET_JSON", "REPORT_DOCX", "REPORT_MD", "REPORT_PDF"} <= set(kinds)
    assert all(a["expires_at"] is None for a in result["artifacts"])

    files: dict[str, bytes] = {}
    for a in result["artifacts"]:
        r = await _get(env, f"/api/v1/artifacts/{a['id']}/download")
        assert r.status_code == 200, (a["filename"], r.text)
        assert r.headers["x-content-type-options"] == "nosniff"
        assert r.headers["content-disposition"].startswith("attachment;")
        assert hashlib.sha256(r.content).hexdigest() == a["sha256"] == r.headers["etag"].strip('"')
        assert len(r.content) == a["size_bytes"] > 0
        files[a["kind"] + ":" + a["filename"]] = r.content

    pdf = files["REPORT_PDF:report.pdf"]
    text = "\n".join(p.extract_text() for p in PdfReader(io.BytesIO(pdf)).pages)
    assert "Sales" in text and "Revenue by region was computed." in text and "Sources" in text
    document = Document(io.BytesIO(files["REPORT_DOCX:report.docx"]))
    assert "Revenue by region was computed.[C1]" in "\n".join(p.text for p in document.paragraphs)
    assert len(document.inline_shapes) == 1  # the chart, as a picture
    csv_files = {k: v for k, v in files.items() if k.startswith("DATASET_CSV:")}
    by_region = next(v for k, v in csv_files.items() if "region" in k)
    rows = list(csv.reader(io.StringIO(by_region.decode().lstrip("﻿"))))
    assert rows[0] == ["region", "sum_revenue"] and rows[1][0] == "East"
    data = json.loads(files["DATASET_JSON:data.json"])
    assert data["result_id"] == result["id"]
    assert all(len(c["result_sha256"]) == 64 for c in data["computations"])

    types = [e.type for e in await env.events()]
    assert types.count("export.queued") == 4 and types.count("export.ready") == 4

    # History.
    r = await _get(env, "/api/v1/results")
    (summary,) = r.json()["items"]
    assert summary["id"] == result["id"] and summary["title"] == "Sales"
    assert summary["task_title"] == "Which regions sell best?"
    r = await _get(env, f"/api/v1/results/{result['id']}")
    assert r.json()["id"] == result["id"]


async def test_on_demand_export_and_retention(engine_env: MakeEnv) -> None:
    env: Env = await engine_env(Script(manager=[plan(LOAD)]), formats=["json"])
    await env.run()
    await _drain_exports(env)
    result_id = (await _get(env, f"/api/v1/tasks/{env.task_id}/result")).json()["id"]
    c, auth = env.account.client, env.account.auth

    r = await c.post(
        "/api/v1/exports", headers=auth, json={"result_id": result_id, "format": "pdf"}
    )
    assert r.status_code == 202, r.text
    job = r.json()
    assert job["status"] == "PENDING" and job["on_demand"]
    again = await c.post(
        "/api/v1/exports", headers=auth, json={"result_id": result_id, "format": "pdf"}
    )
    assert again.json()["id"] == job["id"]  # one job while it is pending
    await _drain_exports(env)
    job = (await _get(env, f"/api/v1/exports/{job['id']}")).json()
    assert job["status"] == "DONE" and len(job["artifact_ids"]) == 1
    artifact_id = job["artifact_ids"][0]
    meta = (await _get(env, f"/api/v1/artifacts/{artifact_id}")).json()
    assert meta["kind"] == "REPORT_PDF" and meta["expires_at"] is not None

    # Retention: once expired, the file and its record go; the job says so.
    async with env.db.system_session() as s, s.begin():
        await s.execute(
            update(Artifact)
            .where(Artifact.id == artifact_id)
            .values(expires_at=utcnow() - timedelta(seconds=1))
        )
    assert env.engine.exports is not None
    assert await env.engine.exports.sweep()
    assert (await _get(env, f"/api/v1/artifacts/{artifact_id}")).status_code == 404
    job = (await _get(env, f"/api/v1/exports/{job['id']}")).json()
    assert job["status"] == "EXPIRED" and job["artifact_ids"] == []
    (row,) = await env.rows(Export, Export.format == "json")
    assert row.status is ExportStatus.DONE, row.error  # delivery-time exports never expire

    r = await c.post(
        "/api/v1/exports", headers=auth, json={"result_id": result_id, "format": "xls"}
    )
    assert r.status_code == 422


async def test_undelivered_result_is_visible_but_not_exportable(engine_env: MakeEnv) -> None:
    env: Env = await engine_env(Script(manager=[plan(LOAD)], verdict=VERDICT_FAIL))
    wf = await env.run(max_ticks=80)
    assert wf.status is WorkflowStatus.FAILED
    r = await _get(env, f"/api/v1/tasks/{env.task_id}/result")
    assert r.status_code == 200
    result = r.json()
    assert not result["delivered"] and result["verification"]["status"] == "FAIL"
    assert result["verification"]["round"] == 3 and result["exports"] == []
    r = await env.account.client.post(
        "/api/v1/exports",
        headers=env.account.auth,
        json={"result_id": result["id"], "format": "pdf"},
    )
    assert r.status_code == 409
    assert (await _get(env, "/api/v1/results")).json()["items"] == []
    items = (await _get(env, "/api/v1/results?include_undelivered=true")).json()["items"]
    assert [i["delivered"] for i in items] == [False]


async def test_rerun_starts_a_new_version(engine_env: MakeEnv) -> None:
    env: Env = await engine_env(Script(manager=[plan(LOAD)]))
    await env.run()
    await _drain_exports(env)
    c, auth = env.account.client, env.account.auth
    first = (await _get(env, f"/api/v1/tasks/{env.task_id}/result")).json()

    r = await c.post(
        f"/api/v1/tasks/{env.task_id}/rerun", headers=auth, json={"instructions": "Use EUR."}
    )
    assert r.status_code == 201, r.text
    task = r.json()
    assert task["status"] == "QUEUED" and task["instructions"] == "Use EUR."
    assert task["current_workflow"]["version_no"] == 2
    assert (await c.post(f"/api/v1/tasks/{env.task_id}/rerun", headers=auth)).status_code == 409
    assert (await _get(env, f"/api/v1/tasks/{env.task_id}/result")).status_code == 404

    env.workflow_id = __import__("uuid").UUID(task["current_workflow"]["id"])
    wf = await env.run()
    assert wf.status is WorkflowStatus.COMPLETED, wf.failure_reason
    assert (await env.task()).status is TaskStatus.COMPLETED
    manager_prompts = [p for role, p in env.script.prompts if role == "Manager"]
    assert "Use EUR." in manager_prompts[-1]
    versions = (await _get(env, f"/api/v1/tasks/{env.task_id}/workflows")).json()
    assert [(v["version_no"], v["status"]) for v in versions] == [
        (2, "COMPLETED"),
        (1, "COMPLETED"),
    ]
    second = (await _get(env, f"/api/v1/tasks/{env.task_id}/result")).json()
    assert second["id"] != first["id"]
    assert len((await _get(env, "/api/v1/results")).json()["items"]) == 2
    # The first run's result and files are untouched.
    old = await _get(env, f"/api/v1/results/{first['id']}")
    assert old.status_code == 200 and old.json()["artifacts"] == first["artifacts"]


async def test_other_users_cannot_export(engine_env: MakeEnv, sign_up: SignUp) -> None:
    env: Env = await engine_env(Script(manager=[plan(LOAD)]))
    await env.run()
    result_id = (await _get(env, f"/api/v1/tasks/{env.task_id}/result")).json()["id"]
    other = await sign_up(email="trudy@example.com")
    r = await other.client.post(
        "/api/v1/exports", headers=other.auth, json={"result_id": result_id, "format": "pdf"}
    )
    assert r.status_code == 404
    assert (await other.client.get("/api/v1/results", headers=other.auth)).json()["items"] == []
