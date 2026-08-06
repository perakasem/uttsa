"""Async engine, session factory, and the request-scoped actor GUC.

FastAPI connects as `app_login` (LOGIN, NOINHERIT) and immediately becomes `app`, which is
where every grant and every RLS policy lives. NOINHERIT is the point: without the role
switch the connection has no privileges at all, so a regression is total and immediate
rather than silent and over-privileged.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from typing import Any

from fastapi import Request
from sqlalchemy import text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from api.config import Settings, assert_connection_role, assert_session_mode

NIL_UUID = uuid.UUID(int=0)

# The GUC every transaction carries. Policies are `TO app USING (true)` today — FastAPI is
# the authorization boundary (PRD §16) — but the actor travels with the transaction from day
# one so audit triggers and GUC-scoped policies can be added later without re-plumbing.
ACTOR_GUC = "app.current_user_id"


def build_engine_kwargs(settings: Settings) -> dict[str, Any]:
    return {
        "echo": False,
        "pool_pre_ping": True,
        "pool_size": 10,
        "max_overflow": 5,
        # asyncpg applies server_settings in the connection startup packet, so the role
        # switch cannot be skipped for an individual checkout. A failure here fails the
        # connection, which is the loud outcome we want.
        "connect_args": {"server_settings": {"role": "app"}},
    }


def create_engine(settings: Settings) -> AsyncEngine:
    kwargs = build_engine_kwargs(settings)
    assert_session_mode(settings.database_url, kwargs)
    return create_async_engine(settings.database_url, **kwargs)


def create_session_factory(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(engine, expire_on_commit=False, autoflush=False)


async def verify_connection_role(engine: AsyncEngine) -> None:
    """Startup assertion: we are `app`, demoted from a non-privileged login role."""
    async with engine.connect() as conn:
        row = (
            await conn.execute(
                text("SELECT current_user, session_user, current_setting('is_superuser')")
            )
        ).one()
    assert_connection_role(str(row[0]), str(row[1]), str(row[2]))


async def set_current_actor(session: AsyncSession, actor_id: uuid.UUID | None) -> None:
    """Bind the acting user to the current transaction (`SET LOCAL`, not `SET`)."""
    await session.execute(
        text("SELECT set_config(:guc, :val, true)"),
        {"guc": ACTOR_GUC, "val": str(actor_id or NIL_UUID)},
    )


async def session_dependency(request: Request) -> AsyncIterator[AsyncSession]:
    """One transaction per request. Committed on success, rolled back on any exception."""
    factory: async_sessionmaker[AsyncSession] = request.app.state.session_factory
    async with factory() as session:
        await set_current_actor(session, None)
        try:
            yield session
        except Exception:
            await session.rollback()
            raise
        else:
            await session.commit()
