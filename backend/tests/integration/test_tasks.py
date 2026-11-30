from __future__ import annotations

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.workers.file_processor import FileProcessor
from tests.conftest import SignUp, upload
from tests.fixtures.samples import CSV_BYTES

TASKS = "/api/v1/tasks"
GOAL = "Analyze this sales spreadsheet and find the best-performing products."


async def test_create_task_without_files(sign_up: SignUp, db: AsyncEngine) -> None:
    account = await sign_up()
    r = await account.client.post(TASKS, headers=account.auth, json={"goal": GOAL})
    assert r.status_code == 201, r.text
    task = r.json()
    assert task["status"] == "QUEUED"
    assert task["title"] == GOAL
    assert task["settings"] == {
        "require_plan_approval": True,
        "export_formats": ["pdf"],
        "max_cost_usd": None,
    }
    assert task["current_workflow"]["status"] == "PLANNING"
    assert task["current_workflow"]["version_no"] == 1
    async with db.begin() as conn:
        await conn.execute(text("SELECT set_config('app.bypass_rls', 'on', true)"))
        events = (await conn.execute(text("SELECT type, payload FROM workflow_events"))).all()
    assert [(e[0], e[1]["to"]) for e in events] == [("task.status", "QUEUED")]


async def test_create_task_with_ready_files(sign_up: SignUp, processor: FileProcessor) -> None:
    account = await sign_up()
    file_id = (await upload(account, "sales.csv", CSV_BYTES)).json()["id"]

    r = await account.client.post(
        TASKS, headers=account.auth, json={"goal": GOAL, "file_ids": [file_id]}
    )
    assert r.status_code == 409
    assert r.json()["code"] == "files_not_ready"
    assert r.json()["file_ids"] == [file_id]

    while await processor.process_next():
        pass
    r = await account.client.post(
        TASKS,
        headers=account.auth,
        json={
            "goal": GOAL,
            "title": "Q3 products",
            "file_ids": [file_id, file_id],
            "settings": {"require_plan_approval": False, "export_formats": ["pdf", "csv", "pdf"]},
        },
    )
    assert r.status_code == 201, r.text
    task = r.json()
    assert [f["id"] for f in task["files"]] == [file_id]
    assert task["settings"]["export_formats"] == ["pdf", "csv"]
    assert task["title"] == "Q3 products"
    # A file used by a running task can't be deleted.
    r = await account.client.delete(f"/api/v1/files/{file_id}", headers=account.auth)
    assert r.status_code == 409


async def test_create_task_validation(sign_up: SignUp) -> None:
    account = await sign_up()
    for body in [
        {"goal": "too short"},
        {"goal": "   padded    "},
        {"goal": GOAL, "extra": 1},
        {"goal": GOAL, "settings": {"export_formats": ["exe"]}},
        {"goal": GOAL, "file_ids": ["not-a-uuid"]},
    ]:
        r = await account.client.post(TASKS, headers=account.auth, json=body)
        assert r.status_code == 422, body


async def test_unknown_file_ids_are_rejected(sign_up: SignUp) -> None:
    account = await sign_up()
    r = await account.client.post(
        TASKS,
        headers=account.auth,
        json={"goal": GOAL, "file_ids": ["00000000-0000-7000-8000-000000000000"]},
    )
    assert r.status_code == 404


async def test_history_search_filters_and_pagination(sign_up: SignUp) -> None:
    account = await sign_up()
    goals = [
        "Summarise logistics delivery delays for March",
        "Draft a marketing campaign plan for the spring launch",
        "Review the payment service code for concurrency bugs",
    ]
    for goal in goals:
        assert (
            await account.client.post(TASKS, headers=account.auth, json={"goal": goal})
        ).status_code == 201
    r = await account.client.get(TASKS, headers=account.auth, params={"q": "delivery"})
    assert [t["title"] for t in r.json()["items"]] == [goals[0]]
    r = await account.client.get(TASKS, headers=account.auth, params={"status": "COMPLETED"})
    assert r.json()["items"] == []
    page1 = (await account.client.get(TASKS, headers=account.auth, params={"limit": 2})).json()
    assert [t["title"] for t in page1["items"]] == [goals[2], goals[1]]
    page2 = (
        await account.client.get(
            TASKS, headers=account.auth, params={"limit": 2, "cursor": page1["next_cursor"]}
        )
    ).json()
    assert [t["title"] for t in page2["items"]] == [goals[0]]
    assert page2["next_cursor"] is None


async def test_only_finished_tasks_can_be_deleted(sign_up: SignUp, db: AsyncEngine) -> None:
    account = await sign_up()
    task_id = (await account.client.post(TASKS, headers=account.auth, json={"goal": GOAL})).json()[
        "id"
    ]
    r = await account.client.delete(f"{TASKS}/{task_id}", headers=account.auth)
    assert r.status_code == 409
    async with db.begin() as conn:
        await conn.execute(text("SELECT set_config('app.bypass_rls', 'on', true)"))
        await conn.execute(text("UPDATE tasks SET status = 'CANCELLED'"))
    assert (
        await account.client.delete(f"{TASKS}/{task_id}", headers=account.auth)
    ).status_code == 204
    assert (await account.client.get(f"{TASKS}/{task_id}", headers=account.auth)).status_code == 404
