from __future__ import annotations

import asyncio
import os
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx
import pytest
from alembic import command
from alembic.config import Config
from asgi_lifespan import LifespanManager
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from app.core.config import Environment, Settings
from app.db.base import Base
from app.main import create_app

TEST_DATABASE_URL = os.environ.get(
    "MAP_TEST_DATABASE_URL", "postgresql+asyncpg://map:map@localhost:5432/map_test"
)
BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PASSWORD = "correct horse battery staple"


def alembic_config() -> Config:
    cfg = Config(os.path.join(BACKEND_DIR, "alembic.ini"))
    cfg.set_main_option("script_location", os.path.join(BACKEND_DIR, "migrations"))
    return cfg


def _run_alembic(fn: Callable[[], None]) -> None:
    previous = os.environ.get("MAP_DATABASE_URL")
    os.environ["MAP_DATABASE_URL"] = TEST_DATABASE_URL
    try:
        fn()
    finally:
        if previous is None:
            os.environ.pop("MAP_DATABASE_URL", None)
        else:
            os.environ["MAP_DATABASE_URL"] = previous


@pytest.fixture(scope="session")
async def migrated_db() -> AsyncIterator[AsyncEngine]:
    """Fresh schema for the run: wipe, then apply every migration from scratch."""
    engine = create_async_engine(TEST_DATABASE_URL)
    async with engine.begin() as conn:
        await conn.execute(text("DROP SCHEMA public CASCADE"))
        await conn.execute(text("CREATE SCHEMA public"))
    cfg = alembic_config()
    # env.py runs its own event loop, so run it in a worker thread.
    await asyncio.to_thread(_run_alembic, lambda: command.upgrade(cfg, "head"))
    yield engine
    await engine.dispose()


@pytest.fixture
async def db(migrated_db: AsyncEngine) -> AsyncEngine:
    """Empty every table before the test (keeps the schema)."""
    tables = ", ".join(f'"{t.name}"' for t in Base.metadata.sorted_tables)
    async with migrated_db.begin() as conn:
        await conn.execute(text(f"TRUNCATE {tables} RESTART IDENTITY CASCADE"))
    return migrated_db


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(
        environment=Environment.TEST,
        database_url=TEST_DATABASE_URL,
        log_json=True,
        storage_backend="local",
        storage_local_root=str(tmp_path / "storage"),
        _env_file=None,  # type: ignore[call-arg]
    )


async def _client_for(settings: Settings) -> AsyncIterator[httpx.AsyncClient]:
    app = create_app(settings)
    async with LifespanManager(app) as manager:
        transport = httpx.ASGITransport(app=manager.app)
        # https so the Secure refresh cookie is stored and sent like a browser would.
        async with httpx.AsyncClient(transport=transport, base_url="https://test") as c:
            c.app = app  # type: ignore[attr-defined]
            yield c


@pytest.fixture
async def client(settings: Settings) -> AsyncIterator[httpx.AsyncClient]:
    async for c in _client_for(settings):
        yield c


@pytest.fixture
async def api(db: AsyncEngine, settings: Settings) -> AsyncIterator[httpx.AsyncClient]:
    """Client against a clean, migrated database."""
    async for c in _client_for(settings):
        yield c


@dataclass
class Account:
    email: str
    password: str
    user_id: str
    access_token: str
    client: httpx.AsyncClient
    app: Any = None

    @property
    def auth(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.access_token}"}


XHR = {"X-Requested-With": "XMLHttpRequest"}

SignUp = Callable[..., Awaitable[Account]]


@pytest.fixture
async def sign_up(db: AsyncEngine, settings: Settings) -> AsyncIterator[SignUp]:
    """Create a user and log in, each with its own client (own cookie jar)."""
    clients: list[tuple[httpx.AsyncClient, LifespanManager]] = []

    async def _make(
        email: str = "ada@example.com", password: str = PASSWORD, name: str = "Ada"
    ) -> Account:
        app = create_app(settings)
        manager = LifespanManager(app)
        await manager.__aenter__()
        c = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=manager.app), base_url="https://test"
        )
        clients.append((c, manager))
        r = await c.post(
            "/api/v1/auth/register",
            json={"email": email, "password": password, "display_name": name},
        )
        assert r.status_code == 201, r.text
        r = await c.post("/api/v1/auth/login", json={"email": email, "password": password})
        assert r.status_code == 200, r.text
        body = r.json()
        return Account(email, password, body["user"]["id"], body["access_token"], c, app)

    yield _make
    for c, manager in clients:
        await c.aclose()
        await manager.__aexit__(None, None, None)


# --- files ---------------------------------------------------------------------------------


async def upload(account: Account, name: str, data: bytes) -> httpx.Response:
    return await account.client.post(
        "/api/v1/files",
        headers=account.auth,
        files={"file": (name, data, "application/octet-stream")},
    )


@pytest.fixture
async def processor(settings: Settings, migrated_db: AsyncEngine) -> AsyncIterator[object]:
    from app.db.session import Database
    from app.security.scanner import NoopScanner
    from app.storage.factory import build_object_store
    from app.workers.file_processor import FileProcessor

    db = Database(settings)
    yield FileProcessor(
        db, build_object_store(settings), NoopScanner(), settings, worker_id="test-worker"
    )
    await db.dispose()


# --- tools and agents ------------------------------------------------------------------------


@dataclass
class ToolEnv:
    account: Account
    task_id: str
    file_ids: dict[str, str]  # file name -> id
    runtime: Any
    tools: Any  # ToolContext with every tool allowed

    def context(self, allowed: frozenset[str] | None = None, **kw: Any) -> Any:
        from app.tools.context import ToolContext
        from app.tools.registry import build_tools

        tools = build_tools()
        return ToolContext(
            tools, self.runtime, allowed=allowed if allowed is not None else frozenset(tools), **kw
        )


MakeToolEnv = Callable[..., Awaitable[ToolEnv]]


@pytest.fixture
async def tool_env(
    sign_up: SignUp, settings: Settings, processor: Any, tmp_path: Path
) -> AsyncIterator[MakeToolEnv]:
    """Upload and process files, create a task with them, and build a tool runtime."""
    import uuid

    from app.db.session import Database
    from app.storage.factory import build_object_store
    from app.tools.base import ToolRuntime

    databases: list[Database] = []

    async def _make(files: dict[str, bytes], account: Account | None = None) -> ToolEnv:
        account = account or await sign_up()
        ids = {}
        for name, data in files.items():
            r = await upload(account, name, data)
            assert r.status_code == 201, r.text
            ids[name] = r.json()["id"]
        while await processor.process_next():
            pass
        r = await account.client.post(
            "/api/v1/tasks",
            headers=account.auth,
            json={
                "goal": "Analyse the attached files for the test.",
                "file_ids": list(ids.values()),
            },
        )
        assert r.status_code == 201, r.text
        task_id = r.json()["id"]
        db = Database(settings)
        databases.append(db)
        scratch = tmp_path / f"scratch-{task_id}"
        scratch.mkdir()
        runtime = ToolRuntime(
            owner_id=uuid.UUID(account.user_id),
            task_id=uuid.UUID(task_id),
            db=db,
            store=build_object_store(settings),
            settings=settings,
            scratch=scratch,
            allowed_file_ids=frozenset(uuid.UUID(i) for i in ids.values()),
        )
        env = ToolEnv(account, task_id, ids, runtime, None)
        env.tools = env.context()
        return env

    yield _make
    for db in databases:
        await db.dispose()
