"""Workflow worker: plans queued tasks, runs ready steps, recovers lost ones, and applies
cancellations. All state is in Postgres with leases, so any number of these can run, and a
killed worker's steps are taken over once their lease expires.

Run: ``python -m app.workers.workflow_worker``
"""

from __future__ import annotations

import asyncio
import os
import signal
import socket
import tempfile
from pathlib import Path

from app.core.config import get_settings
from app.db.session import Database
from app.observability.logging import configure_logging, get_logger
from app.orchestration.engine import Engine, EngineConfig
from app.providers.factory import build_llm_client
from app.storage.factory import build_object_store

log = get_logger("worker.workflows")


async def run_forever() -> None:
    settings = get_settings()
    configure_logging(settings.log_level, json=settings.log_json)
    db = Database(settings)
    scratch = Path(tempfile.gettempdir()) / "map-workflows"
    scratch.mkdir(mode=0o700, exist_ok=True)
    engine = Engine(
        db=db,
        store=build_object_store(settings),
        settings=settings,
        llm=build_llm_client(settings),
        config=EngineConfig(concurrency=settings.workflow_worker_concurrency),
        worker_id=f"{socket.gethostname()}:{os.getpid()}",
        scratch_root=scratch,
    )
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, stop.set)
    try:
        await engine.run_forever(stop)
    finally:
        await db.dispose()
        log.info("worker.stopped", worker_id=engine.worker_id)


if __name__ == "__main__":
    asyncio.run(run_forever())
