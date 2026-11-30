"""Async engine and session factory. One engine per process.

Row-level security context: put ``RLS_USER_KEY`` (a user id) or ``RLS_BYPASS_KEY`` (True,
trusted workers only) in ``session.info``. Every transaction the session begins then sets the
matching transaction-local Postgres settings, which the policies from migration 0002 read.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any

from sqlalchemy import Connection, event, text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import Session, SessionTransaction

from app.core.config import Settings

RLS_USER_KEY = "rls_user_id"
RLS_BYPASS_KEY = "rls_bypass"


class RlsSession(Session):
    """Session that applies the RLS context at the start of every transaction."""


@event.listens_for(RlsSession, "after_begin")
def _apply_rls_context(session: Session, _tx: SessionTransaction, conn: Connection) -> None:
    user_id = session.info.get(RLS_USER_KEY)
    if user_id is not None:
        conn.execute(text("SELECT set_config('app.user_id', :uid, true)"), {"uid": str(user_id)})
    if session.info.get(RLS_BYPASS_KEY):
        conn.execute(text("SELECT set_config('app.bypass_rls', 'on', true)"))


def set_rls_user(session: AsyncSession, user_id: object) -> None:
    """Scope this session (current and future transactions) to one user."""
    session.info[RLS_USER_KEY] = str(user_id)
    session.sync_session.info[RLS_USER_KEY] = str(user_id)


class Database:
    def __init__(self, settings: Settings) -> None:
        connect_args: dict[str, Any] = {}
        if settings.database_disable_statement_cache:
            # Transaction-mode poolers (pgbouncer / Supabase :6543) can't hold prepared statements.
            connect_args["statement_cache_size"] = 0
        self.engine: AsyncEngine = create_async_engine(
            str(settings.database_url),
            pool_size=settings.database_pool_size,
            max_overflow=settings.database_max_overflow,
            pool_pre_ping=True,
            connect_args=connect_args,
        )
        self.sessionmaker = async_sessionmaker(
            self.engine, expire_on_commit=False, sync_session_class=RlsSession
        )

    def system_session(self) -> AsyncSession:
        """Session for trusted background work that must see every user's rows."""
        return self.sessionmaker(info={RLS_BYPASS_KEY: True})

    async def session(self) -> AsyncIterator[AsyncSession]:
        async with self.sessionmaker() as session:
            yield session

    async def ping(self) -> None:
        async with self.engine.connect() as conn:
            await conn.execute(text("SELECT 1"))

    async def dispose(self) -> None:
        await self.engine.dispose()
