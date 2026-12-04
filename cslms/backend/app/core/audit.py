"""Append-only audit trail + transactional outbox helpers.

Both write in the caller's transaction, so a business change, its audit
entry and its async side-effects commit or roll back together.
The hash chain is computed by the database trigger (cannot be forged by the app).
"""

from __future__ import annotations

import json
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import correlation_id_var

_INSERT_AUDIT = text("""
    INSERT INTO audit_logs (actor_id, actor_kind, organization_id, action, entity_type, entity_id,
                            before_state, after_state, correlation_id, ip, prev_hash, row_hash)
    VALUES (:actor_id, :actor_kind, :org_id, :action, :entity_type, :entity_id,
            CAST(:before AS jsonb), CAST(:after AS jsonb), :cid, CAST(:ip AS inet), NULL, NULL)
""")

_INSERT_OUTBOX = text("""
    INSERT INTO outbox_events (event_type, aggregate_type, aggregate_id, organization_id, payload)
    VALUES (:event_type, :aggregate_type, :aggregate_id, :org_id, CAST(:payload AS jsonb))
""")


def _json(v: dict[str, Any] | None) -> str | None:
    return None if v is None else json.dumps(v, default=str, sort_keys=True)


async def audit(session: AsyncSession, *, actor_id: UUID | None, actor_kind: str, action: str,
                entity_type: str, entity_id: UUID | None, organization_id: UUID | None,
                before: dict[str, Any] | None = None, after: dict[str, Any] | None = None,
                ip: str | None = None) -> None:
    await session.execute(_INSERT_AUDIT, {
        "actor_id": actor_id, "actor_kind": actor_kind, "org_id": organization_id, "action": action,
        "entity_type": entity_type, "entity_id": entity_id, "before": _json(before), "after": _json(after),
        "cid": correlation_id_var.get(), "ip": ip,
    })


async def emit(session: AsyncSession, *, event_type: str, aggregate_type: str, aggregate_id: UUID,
               organization_id: UUID | None, payload: dict[str, Any] | None = None) -> None:
    """Queue a domain event. Payload carries IDs only (NOT-02): consumers re-read
    content under the *recipient's* access scope before sending anything."""
    await session.execute(_INSERT_OUTBOX, {
        "event_type": event_type, "aggregate_type": aggregate_type, "aggregate_id": aggregate_id,
        "org_id": organization_id, "payload": _json(payload or {}),
    })


VERIFY_CHAIN_SQL = text("""
    SELECT seq, chain_pos, prev_hash, row_hash,
           cslms_sec.audit_row_hash(prev_hash, a) AS recomputed,
           LAG(row_hash) OVER (ORDER BY chain_pos) AS expected_prev
      FROM audit_logs a WHERE chain_pos IS NOT NULL ORDER BY chain_pos
""")


async def seal(session: AsyncSession, batch: int = 1000) -> int:
    """Seal pending audit rows into the hash chain (single sealer; returns rows sealed)."""
    total = 0
    while True:
        n = (await session.execute(text("SELECT cslms_sec.seal_audit(:n)"), {"n": batch})).scalar_one()
        total += n
        if n < batch:
            return total


async def verify_chain(session: AsyncSession) -> dict[str, Any]:
    """Seal anything pending, then recompute the full chain (system context required)."""
    await seal(session)
    checked, first_bad = 0, None
    for r in (await session.execute(VERIFY_CHAIN_SQL)).mappings():
        checked += 1
        expected_prev = r["expected_prev"] or "0" * 64
        if r["recomputed"] != r["row_hash"] or r["prev_hash"] != expected_prev:
            first_bad = r["seq"]
            break
    pending = (await session.execute(text("SELECT count(*) FROM audit_logs WHERE chain_pos IS NULL"))).scalar_one()
    return {"entries_checked": checked, "intact": first_bad is None, "first_broken_seq": first_bad,
            "unsealed": pending}
