from __future__ import annotations

import os
from collections.abc import AsyncIterator

import httpx
import pytest
from asgi_lifespan import LifespanManager

from app.core.config import Environment, Settings
from app.main import create_app

TEST_DATABASE_URL = os.environ.get(
    "MAP_TEST_DATABASE_URL", "postgresql+asyncpg://map:map@localhost:5432/map_test"
)


@pytest.fixture
def settings() -> Settings:
    return Settings(
        environment=Environment.TEST, database_url=TEST_DATABASE_URL, log_json=True, _env_file=None
    )


@pytest.fixture
async def client(settings: Settings) -> AsyncIterator[httpx.AsyncClient]:
    app = create_app(settings)
    async with LifespanManager(app) as manager:
        transport = httpx.ASGITransport(app=manager.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
            yield c
