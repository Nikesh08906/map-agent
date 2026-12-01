"""HTTP API of the sandbox-runner. Only reachable on the private network, token-protected."""

from __future__ import annotations

import asyncio
import hmac
from typing import Annotated

from fastapi import Depends, FastAPI, Header, HTTPException, status

from runner.config import RunnerSettings
from runner.docker_exec import run_in_container
from runner.models import RunRequest, RunResult


def create_app(settings: RunnerSettings | None = None) -> FastAPI:
    settings = settings or RunnerSettings()
    app = FastAPI(title="MAP sandbox-runner", docs_url=None, redoc_url=None, openapi_url=None)
    slots = asyncio.Semaphore(settings.max_concurrent_runs)
    expected = f"Bearer {settings.token.get_secret_value()}".encode()

    def authorise(authorization: Annotated[str | None, Header()] = None) -> None:
        if authorization is None or not hmac.compare_digest(authorization.encode(), expected):
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, "invalid token")

    @app.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.post("/v1/runs", dependencies=[Depends(authorise)])
    async def create_run(request: RunRequest) -> RunResult:
        if slots.locked():
            raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, "runner busy")
        async with slots:
            return await run_in_container(settings, request)

    return app
