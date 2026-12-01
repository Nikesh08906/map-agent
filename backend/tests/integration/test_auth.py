from __future__ import annotations

import httpx
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.models import AuditLog
from tests.conftest import PASSWORD, XHR, Account, SignUp

REGISTER = "/api/v1/auth/register"
LOGIN = "/api/v1/auth/login"
REFRESH = "/api/v1/auth/refresh"
LOGOUT = "/api/v1/auth/logout"
ME = "/api/v1/users/me"


async def audit_actions(db: AsyncEngine) -> list[str]:
    async with db.connect() as conn:
        rows = await conn.execute(select(AuditLog.action).order_by(AuditLog.created_at))
        return [r[0] for r in rows]


# --- registration -------------------------------------------------------------------------


async def test_register_creates_user_without_leaking_hash(api: httpx.AsyncClient) -> None:
    r = await api.post(
        REGISTER,
        json={
            "email": "Ada@Example.com",
            "password": PASSWORD,
            "display_name": "  Ada   Lovelace ",
        },
    )
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["email"] == "ada@example.com"
    assert body["display_name"] == "Ada Lovelace"
    assert "password" not in r.text and "hash" not in r.text


async def test_register_duplicate_email_is_case_insensitive(api: httpx.AsyncClient) -> None:
    data = {"email": "ada@example.com", "password": PASSWORD, "display_name": "Ada"}
    assert (await api.post(REGISTER, json=data)).status_code == 201
    r = await api.post(REGISTER, json={**data, "email": "ADA@example.com"})
    assert r.status_code == 409
    assert r.json()["code"] == "conflict"


async def test_register_rejects_weak_passwords(api: httpx.AsyncClient) -> None:
    for weak in ["short", "aaaaaaaaaaaaaaaa", "ada@example.com!!", " padded password "]:
        r = await api.post(
            REGISTER, json={"email": "ada@example.com", "password": weak, "display_name": "Ada"}
        )
        assert r.status_code == 422, weak
        assert r.json()["code"] == "weak_password"


async def test_register_validates_email(api: httpx.AsyncClient) -> None:
    r = await api.post(
        REGISTER, json={"email": "nope", "password": PASSWORD, "display_name": "Ada"}
    )
    assert r.status_code == 422
    assert r.json()["errors"][0]["loc"] == ["body", "email"]


# --- login ----------------------------------------------------------------------------------


async def test_login_sets_hardened_refresh_cookie(sign_up: SignUp) -> None:
    account = await sign_up()
    r = await account.client.post(LOGIN, json={"email": account.email, "password": PASSWORD})
    cookie = r.headers["set-cookie"].lower()
    for attr in ["httponly", "secure", "samesite=strict", "path=/api/v1/auth", "max-age="]:
        assert attr in cookie
    assert r.headers["cache-control"] == "no-store"
    assert r.json()["token_type"] == "bearer"


async def test_login_failures_are_indistinguishable(
    api: httpx.AsyncClient, sign_up: SignUp
) -> None:
    await sign_up()
    wrong_pw = await api.post(LOGIN, json={"email": "ada@example.com", "password": "x" * 14})
    unknown = await api.post(LOGIN, json={"email": "who@example.com", "password": "x" * 14})
    assert wrong_pw.status_code == unknown.status_code == 401
    assert wrong_pw.json()["detail"] == unknown.json()["detail"]
    assert wrong_pw.headers["www-authenticate"] == "Bearer"


async def test_repeated_login_failures_are_rate_limited(
    api: httpx.AsyncClient, sign_up: SignUp, db: AsyncEngine
) -> None:
    await sign_up()
    for _ in range(5):
        r = await api.post(LOGIN, json={"email": "ada@example.com", "password": "x" * 14})
        assert r.status_code == 401
    r = await api.post(LOGIN, json={"email": "ada@example.com", "password": PASSWORD})
    assert r.status_code == 429
    assert int(r.headers["retry-after"]) > 0
    assert (await audit_actions(db)).count("auth.login_failed") == 5


# --- authenticated access -------------------------------------------------------------------


async def test_me_requires_a_valid_token(api: httpx.AsyncClient, sign_up: SignUp) -> None:
    account = await sign_up()
    assert (await api.get(ME)).status_code == 401
    assert (await api.get(ME, headers={"Authorization": "Bearer junk"})).status_code == 401
    r = await account.client.get(ME, headers=account.auth)
    assert r.status_code == 200
    assert r.json()["id"] == account.user_id


async def test_profile_update(sign_up: SignUp) -> None:
    account = await sign_up()
    r = await account.client.patch(ME, headers=account.auth, json={"display_name": "Countess"})
    assert r.status_code == 200 and r.json()["display_name"] == "Countess"
    r = await account.client.patch(ME, headers=account.auth, json={"display_name": "   "})
    assert r.status_code == 422


# --- refresh rotation -----------------------------------------------------------------------


async def test_refresh_requires_csrf_header(sign_up: SignUp) -> None:
    account = await sign_up()
    r = await account.client.post(REFRESH)
    assert r.status_code == 403


async def test_refresh_rotates_and_detects_reuse(sign_up: SignUp, db: AsyncEngine) -> None:
    account = await sign_up()
    client = account.client
    stolen = client.cookies.get("map_refresh")
    assert stolen

    r = await client.post(REFRESH, headers=XHR)
    assert r.status_code == 200, r.text
    new_access = r.json()["access_token"]
    rotated = client.cookies.get("map_refresh")
    assert rotated and rotated != stolen
    assert (await client.get(ME, headers={"Authorization": f"Bearer {new_access}"})).is_success

    # Attacker replays the old (rotated) refresh token: whole session family is revoked.
    client.cookies.clear()
    replay = await client.post(REFRESH, headers={**XHR, "Cookie": f"map_refresh={stolen}"})
    assert replay.status_code == 401
    legit = await client.post(REFRESH, headers={**XHR, "Cookie": f"map_refresh={rotated}"})
    assert legit.status_code == 401
    # ... and access tokens from that session stop working immediately.
    assert (
        await client.get(ME, headers={"Authorization": f"Bearer {new_access}"})
    ).status_code == 401
    assert "auth.refresh_reuse_detected" in await audit_actions(db)


async def test_refresh_without_cookie_is_rejected(api: httpx.AsyncClient) -> None:
    assert (await api.post(REFRESH, headers=XHR)).status_code == 401


# --- logout and sessions --------------------------------------------------------------------


async def test_logout_ends_the_session(sign_up: SignUp) -> None:
    account = await sign_up()
    r = await account.client.post(LOGOUT, headers=XHR)
    assert r.status_code == 204
    assert (await account.client.get(ME, headers=account.auth)).status_code == 401
    assert (await account.client.post(REFRESH, headers=XHR)).status_code == 401


async def _second_login(account: Account, api: httpx.AsyncClient) -> str:
    r = await api.post(LOGIN, json={"email": account.email, "password": account.password})
    assert r.status_code == 200
    return str(r.json()["access_token"])


async def test_sessions_list_and_revoke(sign_up: SignUp, api: httpx.AsyncClient) -> None:
    account = await sign_up()  # sign_up logs in once; plus the register->login session
    other_access = await _second_login(account, api)

    r = await account.client.get("/api/v1/auth/sessions", headers=account.auth)
    sessions = r.json()
    assert r.status_code == 200 and len(sessions) == 2
    current = [s for s in sessions if s["current"]]
    other = [s for s in sessions if not s["current"]]
    assert len(current) == 1 and len(other) == 1

    r = await account.client.delete(f"/api/v1/auth/sessions/{other[0]['id']}", headers=account.auth)
    assert r.status_code == 204
    assert (
        await api.get(ME, headers={"Authorization": f"Bearer {other_access}"})
    ).status_code == 401
    assert (await account.client.get(ME, headers=account.auth)).status_code == 200


async def test_password_change_revokes_other_sessions(
    sign_up: SignUp, api: httpx.AsyncClient, db: AsyncEngine
) -> None:
    account = await sign_up()
    other_access = await _second_login(account, api)
    url = "/api/v1/users/me/password"

    r = await account.client.post(
        url,
        headers=account.auth,
        json={"current_password": "wrong password!!", "new_password": "another long passphrase"},
    )
    assert r.status_code == 401

    r = await account.client.post(
        url,
        headers=account.auth,
        json={"current_password": PASSWORD, "new_password": "another long passphrase"},
    )
    assert r.status_code == 204
    assert (await account.client.get(ME, headers=account.auth)).status_code == 200
    assert (
        await api.get(ME, headers={"Authorization": f"Bearer {other_access}"})
    ).status_code == 401
    old = await api.post(LOGIN, json={"email": account.email, "password": PASSWORD})
    assert old.status_code == 401
    actions = await audit_actions(db)
    assert {"auth.password_change_failed", "auth.password_changed"} <= set(actions)


async def test_inactive_user_cannot_use_existing_tokens(sign_up: SignUp, db: AsyncEngine) -> None:
    account = await sign_up()
    async with db.begin() as conn:
        await conn.execute(text("UPDATE users SET is_active = false"))
    assert (await account.client.get(ME, headers=account.auth)).status_code == 401
    assert (await account.client.post(REFRESH, headers=XHR)).status_code == 401
