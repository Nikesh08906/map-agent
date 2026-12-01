from __future__ import annotations

from fastapi import APIRouter

from app.api.v1 import (
    agents,
    approvals,
    auth,
    files,
    health,
    results,
    tasks,
    users,
    workflows,
)

api_router = APIRouter(prefix="/api/v1")
api_router.include_router(health.router)
api_router.include_router(auth.router)
api_router.include_router(users.router)
api_router.include_router(files.router)
api_router.include_router(tasks.router)
api_router.include_router(agents.router)
api_router.include_router(workflows.router)
api_router.include_router(approvals.router)
api_router.include_router(results.results)
api_router.include_router(results.artifacts)
api_router.include_router(results.exports)
