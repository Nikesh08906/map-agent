"""Cross-user isolation harness (spec E2E #15: user A cannot access user B's data).

Every route that takes an id of a user-owned resource MUST have a case in ``CASES`` below.
``test_every_owned_resource_route_is_covered`` fails when a new route is added without one,
so the harness grows with the API. Foreign resources must answer 404 (never 403), so that
their existence is not revealed.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass

import pytest
from fastapi.routing import APIRoute

from app.main import create_app
from tests.conftest import Account, SignUp


@dataclass(frozen=True)
class Case:
    method: str
    route: str  # path template exactly as registered
    make_url: Callable[[Account], Awaitable[str]]  # creates A's resource, returns concrete URL
    json: dict[str, object] | None = None


async def _session_url(owner: Account) -> str:
    r = await owner.client.get("/api/v1/auth/sessions", headers=owner.auth)
    return f"/api/v1/auth/sessions/{r.json()[0]['id']}"


CASES: list[Case] = [
    Case("DELETE", "/api/v1/auth/sessions/{session_id}", _session_url),
]

# Routes with path parameters that are not user-owned resources.
EXEMPT: set[tuple[str, str]] = set()


def test_every_owned_resource_route_is_covered() -> None:
    app = create_app()
    parametrised = {
        (method, route.path)
        for route in app.routes
        if isinstance(route, APIRoute) and "{" in route.path
        for method in route.methods
    }
    covered = {(c.method, c.route) for c in CASES} | EXEMPT
    missing = parametrised - covered
    assert not missing, f"Add isolation cases for: {sorted(missing)}"


@pytest.mark.parametrize("case", CASES, ids=lambda c: f"{c.method} {c.route}")
async def test_other_users_resources_are_invisible(case: Case, sign_up: SignUp) -> None:
    owner = await sign_up("owner@example.com", name="Owner")
    intruder = await sign_up("intruder@example.com", name="Intruder")
    url = await case.make_url(owner)

    response = await intruder.client.request(
        case.method, url, headers=intruder.auth, json=case.json
    )
    assert response.status_code == 404, response.text
    assert response.json()["code"] == "not_found"

    # The owner's resource is untouched and still reachable by the owner.
    still_there = await owner.client.get("/api/v1/auth/sessions", headers=owner.auth)
    assert len(still_there.json()) >= 1


async def test_session_lists_are_per_user(sign_up: SignUp) -> None:
    a = await sign_up("a@example.com")
    b = await sign_up("b@example.com")
    a_ids = {s["id"] for s in (await a.client.get("/api/v1/auth/sessions", headers=a.auth)).json()}
    b_ids = {s["id"] for s in (await b.client.get("/api/v1/auth/sessions", headers=b.auth)).json()}
    assert a_ids and b_ids and not (a_ids & b_ids)
