from __future__ import annotations

import httpx
import pytest
from asgi_lifespan import LifespanManager

from app.core.config import Settings
from app.main import create_app


async def test_live(client: httpx.AsyncClient) -> None:
    response = await client.get("/api/v1/health/live")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


@pytest.mark.db
async def test_ready_with_reachable_database(client: httpx.AsyncClient) -> None:
    response = await client.get("/api/v1/health/ready")
    assert response.status_code == 200, response.text
    assert response.json() == {"status": "ok", "checks": {"database": "ok", "storage": "ok"}}


async def test_ready_reports_unreachable_database(settings: Settings) -> None:
    broken = settings.model_copy(
        update={"database_url": "postgresql+asyncpg://map:map@127.0.0.1:1/nope"}
    )
    app = create_app(broken)
    async with LifespanManager(app) as manager:
        transport = httpx.ASGITransport(app=manager.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
            response = await c.get("/api/v1/health/ready")
    assert response.status_code == 503
    assert response.json()["checks"]["database"] == "error"
    assert "nope" not in response.text  # no connection details leak


async def test_request_id_is_generated_and_echoed(client: httpx.AsyncClient) -> None:
    generated = await client.get("/api/v1/health/live")
    assert len(generated.headers["X-Request-ID"]) == 32
    echoed = await client.get("/api/v1/health/live", headers={"X-Request-ID": "client-req-0001"})
    assert echoed.headers["X-Request-ID"] == "client-req-0001"


async def test_unknown_route_returns_problem_json(client: httpx.AsyncClient) -> None:
    response = await client.get("/api/v1/does-not-exist")
    assert response.status_code == 404
    assert response.headers["content-type"].startswith("application/problem+json")
    body = response.json()
    assert body["code"] == "not_found"
    assert body["request_id"] == response.headers["X-Request-ID"]


async def test_metrics_exposed(client: httpx.AsyncClient) -> None:
    await client.get("/api/v1/health/live")
    response = await client.get("/metrics")
    assert response.status_code == 200
    assert "map_http_requests_total" in response.text


async def test_openapi_document_is_served(client: httpx.AsyncClient) -> None:
    response = await client.get("/api/v1/openapi.json")
    assert response.status_code == 200
    assert "/api/v1/health/ready" in response.json()["paths"]


async def test_metrics_use_route_templates_not_raw_paths(client: httpx.AsyncClient) -> None:
    await client.get("/api/v1/health/live")
    await client.get("/api/v1/no-such-route-12345")
    text = (await client.get("/metrics")).text
    assert 'route="/api/v1/health/live"' in text
    assert "no-such-route-12345" not in text


async def test_route_template_replaces_path_parameters(settings: Settings) -> None:
    app = create_app(settings)

    @app.get("/api/v1/items/{item_id}")
    async def item(item_id: str) -> dict[str, str]:
        return {"id": item_id}

    async with LifespanManager(app) as manager:
        transport = httpx.ASGITransport(app=manager.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
            await c.get("/api/v1/items/0193-secret-id")
            text = (await c.get("/metrics")).text
    assert 'route="/api/v1/items/{item_id}"' in text
    assert "0193-secret-id" not in text
