"""SLA clock engine (SLA-01..03, TRI-05, E2E-10).

Model
-----
Each customer ticket gets two clocks: ``first_response`` and ``resolution``.
Elapsed business time is always *derived*:

    elapsed = business_seconds(started_at, end) - Σ business_seconds(pause_i)
    end     = stopped_at or now

so pauses, calendar edits and priority changes never accumulate drift.
``due_at`` is the projected breach instant while running; ``tickets.sla_due_at``
is the earliest running due date (drives the triage queue, TRI-01).

All functions expect the session to be in SYSTEM context (callers wrap them
in ``db.elevated``): SLA bookkeeping is platform-owned data even when a
customer action triggers it.
"""

from __future__ import annotations

import datetime as dt
import json
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import emit
from app.core.config import get_settings
from app.models import CUSTOMER_TYPES, Status, Ticket
from app.modules.sla.calendar import BusinessCalendar, add_business_seconds, business_seconds_between
from app.modules.workflow.fsm import SLA_PAUSED_STATES, SLA_STOP_STATES

RUNNING = ("running", "breached_running")
OPEN = ("running", "breached_running", "paused")


@dataclass
class Clock:
    id: UUID
    ticket_id: UUID
    organization_id: UUID
    policy_id: UUID
    kind: str
    status: str
    target: int
    started_at: dt.datetime
    due_at: dt.datetime
    paused_at: dt.datetime | None
    stopped_at: dt.datetime | None
    breached_at: dt.datetime | None
    calendar: BusinessCalendar | None = None


# ------------------------------------------------------------------ loading

async def load_calendar(db: AsyncSession, calendar_id: UUID | None) -> BusinessCalendar | None:
    if calendar_id is None:
        return None
    row = (await db.execute(text("SELECT timezone, working_hours FROM business_calendars WHERE id = :id"),
                            {"id": calendar_id})).mappings().first()
    if row is None:
        return None
    hol = {r[0] for r in (await db.execute(
        text("SELECT day FROM calendar_holidays WHERE calendar_id = :id"), {"id": calendar_id})).all()}
    wh = row["working_hours"] if isinstance(row["working_hours"], dict) else json.loads(row["working_hours"])
    return BusinessCalendar.from_config(row["timezone"], wh, hol)


async def select_policy(db: AsyncSession, org_id: UUID, priority: str, component_id: UUID | None) -> dict | None:
    """Most specific active policy for tier × priority (× component).
    Calendar: the policy's own, else the organization's, else 24x7."""
    row = (await db.execute(text("""
        SELECT p.id, p.first_response_minutes, p.resolution_minutes,
               COALESCE(p.calendar_id, o.business_calendar_id) AS calendar_id
          FROM sla_policies p JOIN organizations o ON o.id = :org
         WHERE p.is_active AND p.tenant_tier = o.tenant_tier AND p.priority = CAST(:pri AS priority_level)
           AND (p.component_id = :comp OR p.component_id IS NULL)
         ORDER BY p.component_id NULLS LAST LIMIT 1"""),
        {"org": org_id, "pri": priority, "comp": component_id})).mappings().first()
    return dict(row) if row else None


async def _clocks(db: AsyncSession, ticket_id: UUID, statuses: tuple[str, ...] | None = None) -> list[Clock]:
    sql = """SELECT c.id, c.ticket_id, c.organization_id, c.policy_id, c.kind::text AS kind, c.status::text AS status,
                    c.target_business_seconds AS target, c.started_at, c.due_at, c.paused_at, c.stopped_at,
                    c.breached_at, COALESCE(p.calendar_id, o.business_calendar_id) AS calendar_id
               FROM sla_clocks c JOIN sla_policies p ON p.id = c.policy_id
               JOIN organizations o ON o.id = c.organization_id
              WHERE c.ticket_id = :tid"""
    if statuses:
        sql += " AND c.status::text = ANY(:st)"
    rows = (await db.execute(text(sql + " FOR UPDATE OF c"), {"tid": ticket_id, "st": list(statuses or ())})).mappings()
    out = []
    for r in list(rows):
        d = dict(r)
        cal_id = d.pop("calendar_id")
        c = Clock(**d)
        c.calendar = await load_calendar(db, cal_id)
        out.append(c)
    return out


async def elapsed_seconds(db: AsyncSession, c: Clock, now: dt.datetime) -> int:
    end = c.stopped_at or now
    total = business_seconds_between(c.calendar, c.started_at, end)
    for p_from, p_to in (await db.execute(text(
            "SELECT paused_at, resumed_at FROM sla_pauses WHERE clock_id = :id"), {"id": c.id})).all():
        total -= business_seconds_between(c.calendar, max(p_from, c.started_at), min(p_to or end, end))
    return max(total, 0)


# ------------------------------------------------------------------ writing

async def _save(db: AsyncSession, c: Clock) -> None:
    await db.execute(text("""
        UPDATE sla_clocks SET status = CAST(:st AS sla_clock_status), due_at = :due, paused_at = :pa,
               stopped_at = :so, breached_at = :br, policy_id = :pol, target_business_seconds = :tgt
         WHERE id = :id"""), {"st": c.status, "due": c.due_at, "pa": c.paused_at, "so": c.stopped_at,
                              "br": c.breached_at, "pol": c.policy_id, "tgt": c.target, "id": c.id})


async def _project_due(db: AsyncSession, c: Clock, now: dt.datetime) -> None:
    """Recompute ``due_at`` for a running clock from the time still remaining."""
    remaining = c.target - await elapsed_seconds(db, c, now)
    if remaining > 0:
        c.due_at = add_business_seconds(c.calendar, now, remaining)
    elif c.breached_at is None:
        c.due_at = min(c.due_at, now)


async def refresh_ticket_due(db: AsyncSession, ticket: Ticket) -> None:
    due = (await db.execute(text(
        "SELECT min(due_at) FROM sla_clocks WHERE ticket_id = :t AND status::text = ANY(:st)"),
        {"t": ticket.id, "st": list(RUNNING)})).scalar_one_or_none()
    if ticket.sla_due_at != due:
        ticket.sla_due_at = due


# ------------------------------------------------------------- lifecycle API

def applies_to(ticket: Ticket, org_kind: str) -> bool:
    return org_kind == "customer" and ticket.type in CUSTOMER_TYPES


async def on_create(db: AsyncSession, ticket: Ticket, now: dt.datetime) -> None:
    kind = (await db.execute(text("SELECT kind::text FROM organizations WHERE id = :id"),
                             {"id": ticket.organization_id})).scalar_one()
    if not applies_to(ticket, kind):
        return
    priority = (ticket.priority.value if ticket.priority else get_settings().sla_default_priority)
    pol = await select_policy(db, ticket.organization_id, priority, ticket.component_id)
    if pol is None:
        return
    cal = await load_calendar(db, pol["calendar_id"])
    start = ticket.created_at
    for k, minutes in (("first_response", pol["first_response_minutes"]), ("resolution", pol["resolution_minutes"])):
        target = minutes * 60
        await db.execute(text("""
            INSERT INTO sla_clocks (ticket_id, organization_id, policy_id, kind, status, target_business_seconds,
                                    started_at, due_at)
            VALUES (:t, :o, :p, CAST(:k AS sla_clock_kind), 'running', :tgt, :s, :due)
            ON CONFLICT (ticket_id, kind) DO NOTHING"""),
            {"t": ticket.id, "o": ticket.organization_id, "p": pol["id"], "k": k, "tgt": target, "s": start,
             "due": add_business_seconds(cal, start, target)})
    await refresh_ticket_due(db, ticket)


async def on_priority_change(db: AsyncSession, ticket: Ticket, now: dt.datetime) -> None:
    if ticket.priority is None:
        return
    pol = await select_policy(db, ticket.organization_id, ticket.priority.value, ticket.component_id)
    if pol is None:
        return
    for c in await _clocks(db, ticket.id, OPEN):
        c.policy_id = pol["id"]
        c.target = 60 * (pol["first_response_minutes"] if c.kind == "first_response" else pol["resolution_minutes"])
        c.calendar = await load_calendar(db, pol["calendar_id"])
        if c.status in RUNNING:
            await _project_due(db, c, now)
        await _save(db, c)
    await refresh_ticket_due(db, ticket)


async def _pause(db: AsyncSession, ticket: Ticket, reason: str, now: dt.datetime) -> None:
    for c in await _clocks(db, ticket.id, RUNNING):
        c.status, c.paused_at = "paused", now
        await db.execute(text("INSERT INTO sla_pauses (clock_id, paused_at, reason) VALUES (:c, :p, :r)"),
                         {"c": c.id, "p": now, "r": reason})
        await _save(db, c)


async def _resume(db: AsyncSession, ticket: Ticket, now: dt.datetime) -> None:
    for c in await _clocks(db, ticket.id, ("paused",)):
        await db.execute(text("UPDATE sla_pauses SET resumed_at = :n WHERE clock_id = :c AND resumed_at IS NULL"),
                         {"n": now, "c": c.id})
        c.status = "breached_running" if c.breached_at else "running"
        c.paused_at = None
        await _project_due(db, c, now)
        await _save(db, c)


async def _stop(db: AsyncSession, ticket: Ticket, kind: str | None, now: dt.datetime) -> None:
    for c in await _clocks(db, ticket.id, OPEN):
        if kind and c.kind != kind:
            continue
        await db.execute(text("UPDATE sla_pauses SET resumed_at = :n WHERE clock_id = :c AND resumed_at IS NULL"),
                         {"n": now, "c": c.id})
        c.paused_at = None
        c.stopped_at = now
        late = c.breached_at is not None or await elapsed_seconds(db, c, now) > c.target
        if late and c.breached_at is None:
            c.breached_at = now
        c.status = "breached_met" if late else "met"
        await _save(db, c)


async def _reopen(db: AsyncSession, ticket: Ticket, now: dt.datetime) -> None:
    """The resolution clock continues; the closed period does not count (logged as a pause)."""
    for c in await _clocks(db, ticket.id, ("met", "breached_met")):
        if c.kind != "resolution" or c.stopped_at is None:
            continue
        await db.execute(text("INSERT INTO sla_pauses (clock_id, paused_at, resumed_at, reason) "
                              "VALUES (:c, :p, :n, 'closed_before_reopen')"),
                         {"c": c.id, "p": c.stopped_at, "n": now})
        c.stopped_at = None
        c.status = "breached_running" if c.breached_at else "running"
        await _project_due(db, c, now)
        await _save(db, c)


async def on_transition(db: AsyncSession, ticket: Ticket, frm: Status, to: Status, now: dt.datetime) -> None:
    if to in SLA_PAUSED_STATES and frm not in SLA_PAUSED_STATES:
        await _pause(db, ticket, to.value, now)
    elif frm in SLA_PAUSED_STATES and to not in SLA_PAUSED_STATES:
        await _resume(db, ticket, now)
    if to in SLA_STOP_STATES:
        await _stop(db, ticket, None, now)
    elif to == Status.reopened:
        await _reopen(db, ticket, now)
    await refresh_ticket_due(db, ticket)


async def on_first_response(db: AsyncSession, ticket: Ticket, now: dt.datetime) -> None:
    await _stop(db, ticket, "first_response", now)
    await refresh_ticket_due(db, ticket)


# ------------------------------------------------------------------ reading

async def clock_view(db: AsyncSession, ticket_id: UUID, now: dt.datetime) -> list[dict[str, Any]]:
    out = []
    for c in await _clocks(db, ticket_id):
        el = await elapsed_seconds(db, c, now)
        out.append({"kind": c.kind, "status": c.status, "target_seconds": c.target, "elapsed_seconds": el,
                    "percent": round(100 * el / c.target, 1) if c.target else 0.0,
                    "started_at": c.started_at, "due_at": c.due_at if c.status in RUNNING else None,
                    "paused": c.status == "paused", "stopped_at": c.stopped_at, "breached_at": c.breached_at})
    return out


# ------------------------------------------------------------ escalation tick

THRESHOLDS = (50, 75, 100)


async def tick(db: AsyncSession, now: dt.datetime, batch: int = 500) -> int:
    """Fire threshold escalations exactly once per (clock, threshold) (SLA-03).

    50 %  -> only for an UNASSIGNED ticket's first-response clock (TRI-05)
    75 %  -> warning;   100 % -> breach (clock marked breached_running)
    Repeat-safe: sla_escalations PK (clock_id, threshold_pct) + ON CONFLICT DO NOTHING.
    """
    ids = (await db.execute(text("""
        SELECT c.ticket_id FROM sla_clocks c
         WHERE c.status::text = ANY(:st)
           AND NOT EXISTS (SELECT 1 FROM sla_escalations e WHERE e.clock_id = c.id AND e.threshold_pct = 100)
         ORDER BY c.due_at LIMIT :n"""), {"st": list(RUNNING), "n": batch})).scalars().all()
    fired = 0
    for tid in dict.fromkeys(ids):
        assignee = (await db.execute(text("SELECT assignee_id FROM tickets WHERE id = :t"), {"t": tid})).scalar_one()
        for c in await _clocks(db, tid, RUNNING):
            pct = 100 * await elapsed_seconds(db, c, now) / c.target if c.target else 100
            for th in THRESHOLDS:
                if pct < th or (th == 50 and (c.kind != "first_response" or assignee is not None)):
                    continue
                ins = (await db.execute(text("""
                    INSERT INTO sla_escalations (clock_id, threshold_pct, fired_at) VALUES (:c, :t, :n)
                    ON CONFLICT DO NOTHING RETURNING clock_id"""), {"c": c.id, "t": th, "n": now})).first()
                if not ins:
                    continue
                fired += 1
                if th == 100:
                    c.status, c.breached_at = "breached_running", c.breached_at or now
                    await _save(db, c)
                await emit(db, event_type="sla.threshold", aggregate_type="ticket", aggregate_id=tid,
                           organization_id=c.organization_id,
                           payload={"clock": c.kind, "threshold": th, "unassigned": assignee is None})
    return fired
