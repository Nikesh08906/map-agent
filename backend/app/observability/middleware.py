"""ASGI middleware: request id propagation, access logging and HTTP metrics."""

from __future__ import annotations

import time

import structlog
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.requests import Request
from starlette.responses import Response

from app.observability.context import request_id_var, sanitize_request_id
from app.observability.logging import get_logger
from app.observability.metrics import http_request_duration_seconds, http_requests_total

REQUEST_ID_HEADER = "X-Request-ID"
log = get_logger("http")


def _route_template(request: Request) -> str:
    """Low-cardinality route label such as ``/api/v1/tasks/{task_id}``.

    Built from the full request path with matched path-parameter values put back as their
    names, so ids in URLs never explode metric cardinality. Unrouted requests are "unmatched".
    """
    if request.scope.get("route") is None:
        return "unmatched"
    path = request.url.path
    for name, value in (request.scope.get("path_params") or {}).items():
        path = path.replace(f"/{value}", f"/{{{name}}}", 1)
    return path


class RequestContextMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        request_id = sanitize_request_id(request.headers.get(REQUEST_ID_HEADER))
        token = request_id_var.set(request_id)
        structlog.contextvars.bind_contextvars(request_id=request_id)
        start = time.perf_counter()
        status = 500
        try:
            response = await call_next(request)
            status = response.status_code
            response.headers[REQUEST_ID_HEADER] = request_id
            return response
        finally:
            elapsed = time.perf_counter() - start
            route = _route_template(request)
            http_requests_total.labels(request.method, route, str(status)).inc()
            http_request_duration_seconds.labels(request.method, route).observe(elapsed)
            log.info(
                "http.request",
                method=request.method,
                route=route,
                status=status,
                duration_ms=round(elapsed * 1000, 2),
            )
            structlog.contextvars.unbind_contextvars("request_id")
            request_id_var.reset(token)
