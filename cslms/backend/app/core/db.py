"""Database engine and tenant-context binding.

Every unit of work runs in ONE transaction whose first statement binds the
security context with ``set_config(..., is_local => true)``. PostgreSQL RLS
policies (migrations/sql/0002_security.sql) read those settings, so an
application bug that forgets a WHERE clause still cannot cross a tenant
boundary. Settings are transaction-local, so pooled connections never leak a
previous request's context.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine

from app.core.config import get_settings


@dataclass(frozen=True)
class DbContext:
    principal_kind: str               # customer | staff | system
    user_id: UUID | None = None
    tenant_id: UUID | None = None     # customers only
    staff_scope: str = ""             # '*' or comma-separated org UUIDs (staff only)


SYSTEM_CONTEXT = DbContext(principal_kind="system")

_engine: AsyncEngine | None = None
_sessionmaker: async_sessionmaker[AsyncSession] | None = None


def get_engine() -> AsyncEngine:
    global _engine, _sessionmaker
    if _engine is None:
        s = get_settings()
        _engine = create_async_engine(
            s.database_url,
            pool_size=s.db_pool_size,
            max_overflow=s.db_max_overflow,
            pool_timeout=10,
            pool_pre_ping=True,
            connect_args={"server_settings": {
                "statement_timeout": str(s.db_statement_timeout_ms),
                "application_name": "cslms-api",
            }},
        )
        _sessionmaker = async_sessionmaker(_engine, expire_on_commit=False, autoflush=True)
    return _engine


def get_sessionmaker() -> async_sessionmaker[AsyncSession]:
    get_engine()
    assert _sessionmaker is not None
    return _sessionmaker


async def dispose_engine() -> None:
    global _engine, _sessionmaker
    if _engine is not None:
        await _engine.dispose()
    _engine, _sessionmaker = None, None


_SET_CONTEXT = text(
    "SELECT set_config('app.principal_kind', :kind, true),"
    "       set_config('app.user_id', :uid, true),"
    "       set_config('app.tenant_id', :tid, true),"
    "       set_config('app.staff_scope', :scope, true)"
)


async def bind_context(session: AsyncSession, ctx: DbContext) -> None:
    await session.execute(_SET_CONTEXT, {
        "kind": ctx.principal_kind,
        "uid": str(ctx.user_id) if ctx.user_id else "",
        "tid": str(ctx.tenant_id) if ctx.tenant_id else "",
        "scope": ctx.staff_scope if ctx.principal_kind == "staff" else "",
    })
    session.info["db_context"] = ctx


@asynccontextmanager
async def elevated(session: AsyncSession) -> AsyncIterator[AsyncSession]:
    """Temporarily switch the *current transaction* to system context.

    Used for narrowly-scoped internal lookups a customer action needs but must
    not be able to read itself (e.g. SLA policy selection, global key checks).
    Callers must never return elevated query results to the client unfiltered.
    """
    previous: DbContext = session.info.get("db_context") or DbContext(principal_kind="none")
    await bind_context(session, SYSTEM_CONTEXT)
    try:
        yield session
    finally:
        await bind_context(session, previous)


@asynccontextmanager
async def unit_of_work(ctx: DbContext) -> AsyncIterator[AsyncSession]:
    """Open a session + transaction bound to ``ctx``; commit on success."""
    async with get_sessionmaker()() as session:
        async with session.begin():
            await bind_context(session, ctx)
            yield session
