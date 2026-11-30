"""Full MAP stack for browser end-to-end tests: the API, the file processor and the workflow
engine in one process, against a fresh Postgres database, with a *scripted* model.

The scripted model answers each agent with fixed, valid JSON (a plan, a data plan, a chart
spec, insights, a verdict, a report). Everything else is real: HTTP, auth cookies, RLS,
uploads, file processing, the engine's leases and state machine, data computation, chart
rendering, PDF export, SSE. Passing E2E tests therefore say nothing about real model quality.

Never use this outside tests: it enables the mock provider and a throwaway database.

Run (from backend/): ``python -m tests.e2e.serve``  (port: MAP_E2E_PORT, default 8001)
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import signal
import tempfile
from pathlib import Path
from typing import Any

import uvicorn
from alembic import command
from alembic.config import Config
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from app.core.config import Environment, Settings
from app.core.states import ProviderName
from app.db.session import Database
from app.main import create_app
from app.orchestration.engine import Engine, EngineConfig
from app.providers.catalog import ModelCatalog
from app.providers.client import LLMClient
from app.providers.mock import MockProvider
from app.providers.types import ChatRequest
from app.security.scanner import NoopScanner
from app.storage.factory import build_object_store
from app.workers.file_processor import FileProcessor

BACKEND_DIR = Path(__file__).resolve().parents[2]
DATABASE_URL = os.environ.get(
    "MAP_E2E_DATABASE_URL", "postgresql+asyncpg://map:map@localhost:5432/map_e2e"
)
PORT = int(os.environ.get("MAP_E2E_PORT", "8001"))

PLAN = {
    "domain": "ECOMMERCE",
    "rationale": "Compute revenue by region from the file, chart it, then explain it.",
    "criteria": ["Revenue by region is computed."],
    "nodes": [
        {"key": "load", "role": "DATA", "objective": "Compute revenue by region."},
        {
            "key": "chart",
            "role": "VISUALIZATION",
            "objective": "Chart revenue by region.",
            "depends_on": ["load"],
        },
        {
            "key": "analyse",
            "role": "ANALYSIS",
            "objective": "Explain which region leads.",
            "depends_on": ["load"],
        },
    ],
}
REPLIES: dict[str, Any] = {
    "Data": {
        "datasets": [
            {
                "dataset": "D1",
                "clean": {"drop_duplicates": True},
                "aggregations": [
                    {"group_by": ["region"], "metrics": [{"column": "revenue", "fn": "sum"}]}
                ],
            }
        ],
        "rationale": "Revenue by region.",
    },
    "Visualization": {
        "charts": [
            {"table": 1, "type": "bar", "x": "region", "y": ["sum_revenue"], "title": "Revenue"}
        ]
    },
    "Analysis": {
        "insights": [{"text": "East leads on revenue.", "evidence": [1]}],
        "recommendations": [],
        "open_questions": [],
    },
    "Verification": {
        "verdicts": [{"criterion": 1, "verdict": "met", "claims": [1], "reason": "Computed."}]
    },
    "Report": {
        "title": "Revenue by region",
        "executive_summary": [{"text": "Revenue by region was computed.", "claims": [1]}],
        "sections": [{"heading": "Regions", "paragraphs": [], "charts": [1]}],
        "recommendations": [],
        "limitations": [],
    },
}


def scripted_model(req: ChatRequest) -> str:
    system = next(m.content for m in req.messages if "You are the " in m.content)
    role = system.split("You are the ", 1)[1].split(" Agent", 1)[0]
    return json.dumps(PLAN if role == "Manager" else REPLIES[role])


def settings(storage: Path) -> Settings:
    return Settings(
        environment=Environment.TEST,
        database_url=DATABASE_URL,
        storage_backend="local",
        storage_local_root=str(storage),
        llm_mock_enabled=True,
        _env_file=None,  # type: ignore[call-arg]
    )


async def reset_database() -> None:
    """Drop and re-create the schema, then apply every migration."""
    engine = create_async_engine(DATABASE_URL)
    async with engine.begin() as conn:
        await conn.execute(text("DROP SCHEMA public CASCADE"))
        await conn.execute(text("CREATE SCHEMA public"))
    await engine.dispose()
    cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "migrations"))
    os.environ["MAP_DATABASE_URL"] = DATABASE_URL
    await asyncio.to_thread(command.upgrade, cfg, "head")


async def main() -> None:
    await reset_database()
    root = Path(tempfile.mkdtemp(prefix="map-e2e-"))
    cfg = settings(root / "storage")
    db = Database(cfg)
    store = build_object_store(cfg)
    files = FileProcessor(db, store, NoopScanner(), cfg, worker_id="e2e-files")
    engine = Engine(
        db=db,
        store=store,
        settings=cfg,
        llm=LLMClient(
            {ProviderName.MOCK: MockProvider(handler=scripted_model)},
            ModelCatalog({"default": ["MOCK:m"]}),
        ),
        config=EngineConfig(retry_backoff_s=0, poll_interval_s=0.2),
        worker_id="e2e-engine",
        scratch_root=root / "scratch",
    )
    (root / "scratch").mkdir()
    server = uvicorn.Server(
        uvicorn.Config(create_app(cfg), host="127.0.0.1", port=PORT, log_level="warning")
    )
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, stop.set)

    async def process_files() -> None:
        while not stop.is_set():
            if not await files.process_next():
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(stop.wait(), 0.2)

    async def serve() -> None:
        await server.serve()
        stop.set()

    async def shutdown() -> None:
        await stop.wait()
        server.should_exit = True

    await asyncio.gather(serve(), process_files(), engine.run_forever(stop), shutdown())
    await db.dispose()


if __name__ == "__main__":
    asyncio.run(main())
