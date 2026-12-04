"""Reporting: dashboards (REP-02), saved searches (REP-03), safe exports (REP-04/05).

Every metric and export is computed from ``tickets.scoped_select`` — the same
tenant/role scoping as the API (and RLS beneath it) — so a report can never
include rows the caller could not open one by one. Customer audiences get
stage-level, own-org data only: no assignees, internal statuses or risk.
"""

from __future__ import annotations

import csv
import datetime as dt
import io
import json
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Query, status
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from app.core.audit import audit
from app.core.config import get_settings
from app.core.db import elevated
from app.core.errors import Conflict, NotFound
from app.core.principal import Ctx
from app.core.sanitize import csv_safe
from app.models import CUSTOMER_TYPES, Status, Ticket
from app.modules.tickets import schemas as sc
from app.modules.tickets import service as tickets
from app.modules.workflow.fsm import CUSTOMER_STAGE

router = APIRouter(prefix="/api/v1", tags=["reports"])
OPEN = [s for s in Status if s not in (Status.resolved, Status.in_verification, Status.verified, Status.released,
                                       Status.closed, Status.rejected, Status.duplicate)]


# --------------------------------------------------------------- dashboard --

@router.get("/reports/dashboard", summary="REP-02: MTTR, SLA breach rate, reopen count, flow, workload")
async def dashboard(ctx: Ctx, days: int = Query(default=30, ge=7, le=365), project_id: UUID | None = None):
    p = ctx.principal
    p.require("report.read")
    since = dt.datetime.now(dt.UTC) - dt.timedelta(days=days)
    scoped = tickets.scoped_select(ctx).where(Ticket.type.in_(CUSTOMER_TYPES))
    if project_id:
        scoped = scoped.where(Ticket.project_id == project_id)
    # The caller's visible item set, computed once with the API's own scoping (RLS still applies beneath).
    ids = list((await ctx.db.execute(scoped.with_only_columns(Ticket.id))).scalars())
    prm = {"ids": ids, "since": since, "open": [s.value for s in OPEN]}
    head = (await ctx.db.execute(text("""
        SELECT avg(extract(epoch FROM resolved_at - created_at)) FILTER (WHERE resolved_at >= :since) / 3600 AS mttr,
               count(*) FILTER (WHERE created_at >= :since) AS created,
               count(*) FILTER (WHERE resolved_at >= :since) AS resolved
          FROM tickets WHERE id = ANY(:ids)"""), prm)).mappings().one()
    reopened = (await ctx.db.execute(text("""SELECT count(*) FROM ticket_transitions
                                              WHERE ticket_id = ANY(:ids) AND to_status = 'reopened'
                                                AND created_at >= :since"""), prm)).scalar_one()
    async with elevated(ctx.db):   # sla_clocks rows for the already-authorised id set only
        sla_rows = (await ctx.db.execute(text("""
            SELECT kind::text AS kind, count(*) FILTER (WHERE breached_at IS NULL AND status = 'met') AS met,
                   count(*) FILTER (WHERE breached_at IS NOT NULL) AS breached
              FROM sla_clocks WHERE ticket_id = ANY(:ids) AND (stopped_at >= :since OR breached_at >= :since)
             GROUP BY kind"""), prm)).mappings().all()
    by_status = (await ctx.db.execute(text("""SELECT status::text AS s, count(*) AS n FROM tickets
                                               WHERE id = ANY(:ids) AND status::text = ANY(:open) GROUP BY 1"""),
                                      prm)).all()
    weekly = (await ctx.db.execute(text("""
        SELECT to_char(w, 'IYYY-"W"IW') AS week, w::date AS week_start,
               (SELECT count(*) FROM tickets t WHERE t.id = ANY(:ids)
                  AND t.created_at >= w AND t.created_at < w + interval '7 days') AS created,
               (SELECT count(*) FROM tickets t WHERE t.id = ANY(:ids)
                  AND t.resolved_at >= w AND t.resolved_at < w + interval '7 days') AS resolved
          FROM generate_series(date_trunc('week', CAST(:since AS timestamptz)), now(), interval '7 days') w
         ORDER BY w"""), prm)).mappings().all()
    out = {"days": days, "items_in_scope": len(ids),
           "mttr_hours": round(float(head["mttr"]), 3) if head["mttr"] is not None else None,
           "created": head["created"], "resolved": head["resolved"], "reopened": reopened,
           "sla": {r["kind"]: {"met": r["met"], "breached": r["breached"],
                               "breach_rate": round(100 * r["breached"] / (r["met"] + r["breached"]), 1)
                               if r["met"] + r["breached"] else 0.0} for r in sla_rows},
           "weekly": [dict(w) for w in weekly]}
    cs = (await ctx.db.execute(text("""SELECT count(*) AS n, avg(rating) AS avg,
            count(*) FILTER (WHERE rating >= 4) AS good FROM csat_responses
            WHERE ticket_id = ANY(:ids) AND updated_at >= :since"""), prm)).mappings().one()
    out["csat"] = {"responses": cs["n"], "average": round(float(cs["avg"]), 2) if cs["avg"] is not None else None,
                   "satisfied_pct": round(100 * cs["good"] / cs["n"], 1) if cs["n"] else None}
    if p.is_customer:
        stages: dict[str, int] = {}
        for st, n in by_status:
            label = CUSTOMER_STAGE[Status(st)]
            stages[label] = stages.get(label, 0) + n
        out["open_by_stage"] = stages
        return out
    out["open_by_status"] = {st: n for st, n in by_status}
    out["open_by_priority"] = {k or "unset": n for k, n in (await ctx.db.execute(text("""
        SELECT priority::text, count(*) FROM tickets WHERE id = ANY(:ids) AND status::text = ANY(:open)
         GROUP BY 1"""), prm)).all()}
    out["workload"] = [dict(w) for w in (await ctx.db.execute(text("""
        SELECT COALESCE(u.display_name, 'Unassigned') AS assignee, count(*) AS open_items,
               COALESCE(sum(t.story_points), 0) AS points
          FROM tickets t LEFT JOIN users u ON u.id = t.assignee_id
         WHERE t.id = ANY(:ids) AND t.status::text = ANY(:open) GROUP BY 1 ORDER BY 2 DESC LIMIT 20"""),
        prm)).mappings()]
    return out


# ---------------------------------------------------------- saved searches --

class SavedIn(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=100)
    query: sc.SearchRequest
    is_shared: bool = False


@router.post("/saved-searches", status_code=status.HTTP_201_CREATED)
async def save_search(ctx: Ctx, body: SavedIn):
    p = ctx.principal
    q = body.query.model_dump(mode="json", exclude_none=True, exclude={"cursor"})
    if p.is_customer and q.get("status"):
        q.pop("status")          # customers filter by stage only
    try:
        async with ctx.db.begin_nested():
            sid = (await ctx.db.execute(text("""
                INSERT INTO saved_searches (owner_id, organization_id, name, query, is_shared)
                VALUES (:o, :org, :n, CAST(:q AS jsonb), :sh) RETURNING id"""),
                {"o": p.user_id, "org": p.organization_id, "n": body.name, "q": json.dumps(q),
                 "sh": body.is_shared})).scalar_one()
    except IntegrityError:
        raise Conflict("You already have a saved search with this name") from None
    return {"id": sid, "name": body.name, "query": q, "is_shared": body.is_shared}


@router.get("/saved-searches")
async def list_saved(ctx: Ctx):
    rows = (await ctx.db.execute(text("""
        SELECT s.id, s.name, s.query, s.is_shared, s.owner_id = :me AS mine, u.display_name AS owner
          FROM saved_searches s JOIN users u ON u.id = s.owner_id
         WHERE s.organization_id = :org ORDER BY s.name"""),
        {"me": ctx.principal.user_id, "org": ctx.principal.organization_id})).mappings()   # RLS: own or shared
    return [dict(r) for r in rows]


@router.delete("/saved-searches/{sid}", status_code=204, response_model=None)
async def delete_saved(ctx: Ctx, sid: UUID) -> None:
    res = await ctx.db.execute(text("DELETE FROM saved_searches WHERE id = :id AND owner_id = :me RETURNING 1"),
                               {"id": sid, "me": ctx.principal.user_id})
    if res.first() is None:
        raise NotFound()


# ------------------------------------------------------------------ export --

CUSTOMER_COLS = ["key", "title", "type", "stage", "priority", "created_at", "updated_at", "resolution_summary"]
STAFF_COLS = ["key", "organization", "title", "type", "status", "severity", "priority", "assignee", "story_points",
              "fix_version", "sla_due_at", "created_at", "updated_at", "resolved_at"]


@router.get("/tickets/export", summary="REP-04: CSV/XLSX export with row-level access and formula neutralisation")
async def export(ctx: Ctx, format: Literal["csv", "xlsx"] = "csv",  # noqa: A002
                 q: str | None = Query(default=None, max_length=200),
                 status_: list[Status] | None = Query(default=None, alias="status"),
                 stage: list[str] | None = Query(default=None), project_id: UUID | None = None):
    p = ctx.principal
    p.require("report.export")
    f = sc.SearchRequest(q=q, status=status_ if p.is_staff else None, stage=stage, project_id=project_id, limit=100)
    rows: list = []
    cursor = None
    cap = get_settings().export_max_rows
    while len(rows) < cap:
        page = await tickets.search(ctx, f.model_copy(update={"cursor": cursor}))
        rows.extend(page.items)
        cursor = page.next_cursor
        if not cursor:
            break
    rows = rows[:cap]
    if p.is_customer:
        header = CUSTOMER_COLS
        data = [[r.key, r.title, r.type.value, r.stage, r.priority.value if r.priority else "", r.created_at.isoformat(),
                 r.updated_at.isoformat(), r.resolution_summary] for r in rows]
    else:
        orgs = dict((await ctx.db.execute(text("SELECT id, name FROM organizations"))).all())
        names = dict((await ctx.db.execute(text("SELECT id, display_name FROM users WHERE kind = 'staff'"))).all())
        header = STAFF_COLS
        data = [[r.key, orgs.get(r.organization_id, ""), r.title, r.type.value, r.status.value,
                 r.severity.value if r.severity else "", r.priority.value if r.priority else "",
                 names.get(r.assignee_id, "") if r.assignee_id else "", r.story_points or "", r.fix_version or "",
                 r.sla_due_at.isoformat() if r.sla_due_at else "", r.created_at.isoformat(), r.updated_at.isoformat(),
                 r.resolved_at.isoformat() if r.resolved_at else ""] for r in rows]
    safe = [[csv_safe(v) for v in row] for row in data]           # REP-05 on EVERY cell
    await audit(ctx.db, actor_id=p.user_id, actor_kind=p.kind, action="report.export", entity_type="export",
                entity_id=None, organization_id=p.organization_id if p.is_customer else None,
                after={"format": format, "rows": len(safe), "truncated": len(rows) >= cap}, ip=ctx.ip)
    stamp = dt.datetime.now(dt.UTC).strftime("%Y%m%d-%H%M")
    if format == "csv":
        buf = io.StringIO()
        w = csv.writer(buf, quoting=csv.QUOTE_ALL)
        w.writerow(header)
        w.writerows(safe)
        return Response("﻿" + buf.getvalue(), media_type="text/csv; charset=utf-8",
                        headers={"Content-Disposition": f'attachment; filename="cslms-export-{stamp}.csv"'})
    from openpyxl import Workbook
    wb = Workbook(write_only=True)
    ws = wb.create_sheet("Items")
    ws.append(header)
    for row in safe:
        # Strings are written as strings; csv_safe already prefixed formula triggers, and openpyxl only treats
        # values *starting* with '=' as formulas — none can after neutralisation.
        ws.append(row)
    out = io.BytesIO()
    wb.save(out)
    return Response(out.getvalue(), media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f'attachment; filename="cslms-export-{stamp}.xlsx"'})
