"""Postgres row-level security (defence in depth behind application-level owner checks)."""

from __future__ import annotations

import uuid

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

PROBE_ROLE = "map_rls_probe"


async def _as_unprivileged_role(conn: AsyncConnection) -> None:
    """Superusers bypass RLS by design (CI's Postgres user is one), so check policies as an
    ordinary role. A non-superuser test user is already subject to FORCE RLS."""
    is_super = (
        await conn.execute(text("SELECT rolsuper FROM pg_roles WHERE rolname = current_user"))
    ).scalar_one()
    if not is_super:
        return
    exists = (
        await conn.execute(text("SELECT 1 FROM pg_roles WHERE rolname = :r"), {"r": PROBE_ROLE})
    ).first()
    if not exists:
        await conn.execute(text(f"CREATE ROLE {PROBE_ROLE} NOLOGIN NOSUPERUSER NOBYPASSRLS"))
    # The test fixture recreates the public schema, which drops the default USAGE grant.
    await conn.execute(text(f"GRANT USAGE ON SCHEMA public TO {PROBE_ROLE}"))
    await conn.execute(text(f"GRANT SELECT, INSERT ON tasks TO {PROBE_ROLE}"))
    await conn.execute(text(f"SET LOCAL ROLE {PROBE_ROLE}"))


async def _seed(db: AsyncEngine) -> tuple[uuid.UUID, uuid.UUID]:
    a, b = uuid.uuid4(), uuid.uuid4()
    async with db.begin() as conn:
        await conn.execute(text("SELECT set_config('app.bypass_rls', 'on', true)"))
        for user, email in [(a, "a@example.com"), (b, "b@example.com")]:
            await conn.execute(
                text(
                    "INSERT INTO users (id, email, password_hash, display_name, is_active,"
                    " is_admin) VALUES (:id, :e, 'x', 'n', true, false)"
                ),
                {"id": user, "e": email},
            )
            await conn.execute(
                text(
                    "INSERT INTO tasks (id, owner_id, title, goal, settings, status, version)"
                    " VALUES (:t, :o, 't', 'g', '{}', 'CREATED', 1)"
                ),
                {"t": uuid.uuid4(), "o": user},
            )
    return a, b


async def test_rows_are_invisible_without_a_user_context(db: AsyncEngine) -> None:
    await _seed(db)
    async with db.begin() as conn:
        await _as_unprivileged_role(conn)
        assert (await conn.execute(text("SELECT count(*) FROM tasks"))).scalar_one() == 0


async def test_user_context_sees_only_own_rows(db: AsyncEngine) -> None:
    a, _b = await _seed(db)
    async with db.begin() as conn:
        await _as_unprivileged_role(conn)
        await conn.execute(text("SELECT set_config('app.user_id', :u, true)"), {"u": str(a)})
        owners = (await conn.execute(text("SELECT owner_id FROM tasks"))).scalars().all()
        assert owners == [a]


async def test_cannot_insert_rows_for_another_user(db: AsyncEngine) -> None:
    a, b = await _seed(db)
    async with db.connect() as conn:
        tx = await conn.begin()
        await _as_unprivileged_role(conn)
        await conn.execute(text("SELECT set_config('app.user_id', :u, true)"), {"u": str(a)})
        try:
            await conn.execute(
                text(
                    "INSERT INTO tasks (id, owner_id, title, goal, settings, status, version)"
                    " VALUES (:t, :o, 't', 'g', '{}', 'CREATED', 1)"
                ),
                {"t": uuid.uuid4(), "o": b},
            )
            raised = False
        except Exception as exc:  # asyncpg InsufficientPrivilege wrapped by SQLAlchemy
            raised = "row-level security" in str(exc)
        await tx.rollback()
    assert raised
