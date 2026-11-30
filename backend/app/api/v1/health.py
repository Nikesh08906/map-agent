"""Liveness and readiness probes."""

from __future__ import annotations

import asyncio
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from app.api.deps import get_database
from app.db.session import Database
from app.observability.logging import get_logger

router = APIRouter(prefix="/health", tags=["health"])
log = get_logger("health")

CheckStatus = Literal["ok", "error"]


class LiveResponse(BaseModel):
    status: Literal["ok"] = "ok"


class ReadyResponse(BaseModel):
    status: CheckStatus
    checks: dict[str, CheckStatus]


@router.get("/live", response_model=LiveResponse)
async def live() -> LiveResponse:
    return LiveResponse()


@router.get(
    "/ready",
    response_model=ReadyResponse,
    responses={503: {"model": ReadyResponse, "description": "A dependency is unavailable"}},
)
async def ready(request: Request, db: Annotated[Database, Depends(get_database)]) -> JSONResponse:
    checks: dict[str, CheckStatus] = {}
    try:
        await asyncio.wait_for(db.ping(), timeout=3)
        checks["database"] = "ok"
    except Exception as exc:  # report, never raise: this endpoint must answer
        log.warning("health.database_unavailable", error_type=type(exc).__name__)
        checks["database"] = "error"
    try:
        await asyncio.wait_for(request.app.state.object_store.ping(), timeout=3)
        checks["storage"] = "ok"
    except Exception as exc:
        log.warning("health.storage_unavailable", error_type=type(exc).__name__)
        checks["storage"] = "error"
    overall: CheckStatus = "ok" if all(v == "ok" for v in checks.values()) else "error"
    body = ReadyResponse(status=overall, checks=checks)
    return JSONResponse(body.model_dump(), status_code=200 if overall == "ok" else 503)
