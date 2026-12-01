"""ASGI application factory."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from starlette.responses import Response

from app.api.errors import install_error_handlers
from app.api.limits import BodySizeLimitMiddleware
from app.api.v1.router import api_router
from app.core.config import Settings, get_settings
from app.db.session import Database
from app.observability.logging import configure_logging, get_logger
from app.observability.metrics import registry
from app.observability.middleware import RequestContextMiddleware
from app.providers.factory import build_catalog
from app.security.rate_limit import RateLimiter
from app.storage.factory import build_object_store


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(settings.log_level, json=settings.log_json)
    log = get_logger("app")

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        app.state.db = Database(settings)
        log.info("app.startup", environment=settings.environment.value)
        try:
            yield
        finally:
            await app.state.db.dispose()
            log.info("app.shutdown")

    app = FastAPI(
        title="MAP API",
        version="0.1.0",
        description="Multi-Agent Task Automation Platform",
        lifespan=lifespan,
        openapi_url="/api/v1/openapi.json",
        docs_url="/api/docs",
        redoc_url=None,
    )
    app.state.settings = settings
    app.state.rate_limiter = RateLimiter()
    app.state.object_store = build_object_store(settings)
    # Parse model routes at startup so a bad MAP_LLM_ROUTES fails fast, not mid-workflow.
    app.state.llm_catalog = build_catalog(settings)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_allow_origins,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PATCH", "DELETE"],
        allow_headers=[
            "Authorization",
            "Content-Type",
            "X-Request-ID",
            "X-Requested-With",
            "Idempotency-Key",
            "Last-Event-ID",
        ],
        expose_headers=["X-Request-ID", "Retry-After"],
    )
    app.add_middleware(
        BodySizeLimitMiddleware,
        default_limit=settings.max_json_body_bytes,
        upload_limit=settings.max_upload_bytes,
    )
    app.add_middleware(RequestContextMiddleware)
    install_error_handlers(app)
    app.include_router(api_router)

    @app.get("/metrics", include_in_schema=False)
    async def metrics() -> Response:
        return Response(generate_latest(registry), media_type=CONTENT_TYPE_LATEST)

    return app
