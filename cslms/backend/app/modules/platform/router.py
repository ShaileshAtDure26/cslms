"""Health checks (NFR-03) and audit log access (SEC-07)."""

from __future__ import annotations

import datetime as dt
import time
from uuid import UUID

from fastapi import APIRouter, Query
from fastapi.responses import JSONResponse
from sqlalchemy import select, text

from app.core.audit import verify_chain
from app.core.config import get_settings
from app.core.db import elevated, get_engine
from app.core.principal import Ctx
from app.models import AuditLog

health = APIRouter(prefix="/healthz", tags=["health"])
audit_router = APIRouter(prefix="/api/v1/audit-logs", tags=["audit"])


@health.get("/liveness")
async def liveness() -> dict:
    return {"status": "ok"}


@health.get("/readiness")
async def readiness() -> JSONResponse:
    checks: dict[str, dict] = {}
    t0 = time.perf_counter()
    try:
        async with get_engine().connect() as conn:
            await conn.execute(text("SELECT 1"))
        checks["database"] = {"ok": True, "latency_ms": round((time.perf_counter() - t0) * 1000, 1)}
    except Exception:  # noqa: BLE001
        checks["database"] = {"ok": False}
    url = get_settings().valkey_url
    if url:
        try:
            import redis.asyncio as redis
            t1 = time.perf_counter()
            client = redis.from_url(url, socket_connect_timeout=1)
            await client.ping()
            await client.aclose()
            checks["queue"] = {"ok": True, "latency_ms": round((time.perf_counter() - t1) * 1000, 1)}
        except Exception:  # noqa: BLE001
            checks["queue"] = {"ok": False}
    ok = all(c["ok"] for c in checks.values())
    return JSONResponse({"status": "ready" if ok else "degraded", "checks": checks}, status_code=200 if ok else 503)


@audit_router.get("")
async def list_audit(ctx: Ctx, entity_type: str | None = None, entity_id: UUID | None = None,
                     organization_id: UUID | None = None, action: str | None = None,
                     since: dt.datetime | None = None, limit: int = Query(default=50, ge=1, le=100),
                     before_seq: int | None = None):
    ctx.principal.require("audit.read")
    stmt = select(AuditLog).order_by(AuditLog.seq.desc()).limit(limit)
    for col, val in ((AuditLog.entity_type, entity_type), (AuditLog.entity_id, entity_id),
                     (AuditLog.organization_id, organization_id), (AuditLog.action, action)):
        if val is not None:
            stmt = stmt.where(col == val)
    if since:
        stmt = stmt.where(AuditLog.created_at >= since)
    if before_seq:
        stmt = stmt.where(AuditLog.seq < before_seq)
    rows = (await ctx.db.execute(stmt)).scalars()   # RLS: staff only, within tenant scope
    return [{"seq": r.seq, "id": r.id, "created_at": r.created_at, "actor_id": r.actor_id, "actor_kind": r.actor_kind,
             "organization_id": r.organization_id, "action": r.action, "entity_type": r.entity_type,
             "entity_id": r.entity_id, "before": r.before_state, "after": r.after_state,
             "correlation_id": r.correlation_id, "row_hash": r.row_hash} for r in rows]


@audit_router.get("/verify", summary="Verify the tamper-evident hash chain")
async def verify(ctx: Ctx):
    ctx.principal.require("audit.read")
    if not ctx.principal.has_global_scope:
        ctx.principal.require("admin.config")
    async with elevated(ctx.db):
        return await verify_chain(ctx.db)
