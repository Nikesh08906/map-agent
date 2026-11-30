"""Prometheus metrics. Exposed at /metrics (restrict to the internal network in production)."""

from __future__ import annotations

from prometheus_client import CollectorRegistry, Counter, Histogram

registry = CollectorRegistry(auto_describe=True)

http_requests_total = Counter(
    "map_http_requests_total",
    "HTTP requests handled",
    ["method", "route", "status"],
    registry=registry,
)
http_request_duration_seconds = Histogram(
    "map_http_request_duration_seconds",
    "HTTP request latency",
    ["method", "route"],
    registry=registry,
)
