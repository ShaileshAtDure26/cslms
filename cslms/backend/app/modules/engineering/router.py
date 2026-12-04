"""Phase 6 engineering basics: hierarchy, watching, staff directory, labels, backlog ranking,
bulk actions and time logging.

Everything here is staff-only. Each item-level operation goes through the same scoped
``tickets.resolve`` (application wall) as the main ticket API, under PostgreSQL RLS (database
wall). Bulk actions apply the normal per-item update/transition code, so every permission
check and workflow guard still runs for every item, and each item succeeds or fails on its own.
"""

from __future__ import annotations

import csv
import datetime as dt
import io
from typing import Any, Literal
from uuid import UUID

from fastapi import APIRouter, Query, status
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text

from app.core.audit import audit
from app.core.db import elevated
from app.core.errors import AppError, Forbidden, NotFound, Unprocessable
from app.core.principal import Ctx
from app.core.sanitize import clean_text
from app.models import Priority, Status, Ticket, WorkItemType
from app.modules.tickets import schemas as sc
from app.modules.tickets import service as tickets
from app.modules.workflow.fsm import TransitionInput
from app.modules.workflow.service import transition

router = APIRouter(prefix="/api/v1", tags=["engineering"])

CLOSED_FOR_BACKLOG = ("resolved", "in_verification", "verified", "released", "closed", "rejected", "duplicate")
RANK_STEP = 1024.0


class _In(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


def _staff(ctx: Ctx) -> None:
    if not ctx.principal.is_staff:
        raise NotFound()


async def _project(ctx: Ctx, project_id: UUID, perm: str = "ticket.read_internal") -> None:
    _staff(ctx)
    ctx.principal.require(perm, project_id=project_id)
    pids = ctx.principal.project_ids
    if pids is not None and project_id not in pids:
        raise NotFound()
    if not (await ctx.db.execute(text("SELECT 1 FROM projects WHERE id = :p"), {"p": project_id})).first():
        raise NotFound()


def _brief(t: Ticket) -> dict[str, Any]:
    return {"id": t.id, "key": t.key, "type": t.type.value, "title": t.title, "status": t.status.value,
            "priority": t.priority.value if t.priority else None, "assignee_id": t.assignee_id,
            "story_points": t.story_points, "labels": t.labels, "sprint_id": t.sprint_id,
            "organization_id": t.organization_id, "parent_id": t.parent_id, "backlog_rank": t.backlog_rank}


# ------------------------------------------------------------------ hierarchy

@router.get("/tickets/{ref}/children", summary="Direct children of an item (epic → stories → tasks → sub-tasks)")
async def children(ctx: Ctx, ref: str):
    _staff(ctx)
    t = await tickets.resolve(ctx, ref)
    rows = (await ctx.db.execute(tickets.scoped_select(ctx).where(Ticket.parent_id == t.id)
                                 .order_by(Ticket.created_at))).scalars()
    return [_brief(c) for c in rows]


# ------------------------------------------------------------------- watching

@router.get("/tickets/{ref}/watchers")
async def watchers(ctx: Ctx, ref: str):
    _staff(ctx)
    t = await tickets.resolve(ctx, ref)
    rows = (await ctx.db.execute(text("""
        SELECT u.id, u.display_name, u.kind::text AS kind FROM ticket_watchers w JOIN users u ON u.id = w.user_id
         WHERE w.ticket_id = :t ORDER BY u.display_name"""), {"t": t.id})).mappings()
    out = [dict(r) for r in rows]
    return {"watching": any(r["id"] == ctx.principal.user_id for r in out), "watchers": out}


@router.put("/tickets/{ref}/watch", status_code=204, response_model=None, summary="Watch an item (get notified)")
async def watch(ctx: Ctx, ref: str) -> None:
    _staff(ctx)
    t = await tickets.resolve(ctx, ref)
    await ctx.db.execute(text("""INSERT INTO ticket_watchers (ticket_id, organization_id, user_id)
                                 VALUES (:t, :o, :u) ON CONFLICT DO NOTHING"""),
                         {"t": t.id, "o": t.organization_id, "u": ctx.principal.user_id})


@router.delete("/tickets/{ref}/watch", status_code=204, response_model=None)
async def unwatch(ctx: Ctx, ref: str) -> None:
    _staff(ctx)
    t = await tickets.resolve(ctx, ref)
    await ctx.db.execute(text("DELETE FROM ticket_watchers WHERE ticket_id = :t AND user_id = :u"),
                         {"t": t.id, "u": ctx.principal.user_id})


# ------------------------------------------------------------ staff directory

@router.get("/staff-directory", summary="Active staff for @mentions and assignment pickers")
async def staff_directory(ctx: Ctx, q: str = Query(default="", max_length=100), limit: int = Query(default=10, le=50)):
    _staff(ctx)
    async with elevated(ctx.db):   # staff names only; never customer users
        rows = (await ctx.db.execute(text("""
            SELECT id, display_name, email FROM users
             WHERE kind = 'staff' AND status = 'active'
               AND (:q = '' OR display_name ILIKE :like OR email ILIKE :like)
             ORDER BY display_name LIMIT :n"""), {"q": q, "like": f"%{q}%", "n": limit})).mappings()
        return [dict(r) for r in rows]


# --------------------------------------------------------------------- labels

@router.get("/projects/{project_id}/labels", summary="Labels in use in a project, most used first")
async def project_labels(ctx: Ctx, project_id: UUID):
    await _project(ctx, project_id)
    rows = (await ctx.db.execute(text("""
        SELECT lab AS label, count(*) AS uses FROM tickets, unnest(labels) AS lab
         WHERE project_id = :p GROUP BY lab ORDER BY count(*) DESC, lab LIMIT 200"""), {"p": project_id})).mappings()
    return [dict(r) for r in rows]


# -------------------------------------------------------------------- backlog

def _backlog_stmt(ctx: Ctx, project_id: UUID):
    return (tickets.scoped_select(ctx)
            .where(Ticket.project_id == project_id, Ticket.sprint_id.is_(None),
                   Ticket.status.notin_([Status(s) for s in CLOSED_FOR_BACKLOG]), Ticket.status != Status.new,
                   Ticket.type != WorkItemType.epic))       # epics group work; their stories are planned


def _backlog_order(stmt):
    return stmt.order_by(Ticket.backlog_rank.asc().nulls_last(), Ticket.priority.asc().nulls_last(),
                         Ticket.created_at)


@router.get("/projects/{project_id}/backlog", summary="Ranked backlog: open, triaged work (not epics) not in a sprint")
async def backlog(ctx: Ctx, project_id: UUID, limit: int = Query(default=200, ge=1, le=500)):
    await _project(ctx, project_id)
    rows = (await ctx.db.execute(_backlog_order(_backlog_stmt(ctx, project_id)).limit(limit))).scalars()
    return [_brief(t) for t in rows]


class RankIn(_In):
    above: str | None = Field(default=None, max_length=40)   # key of the item that should end up directly above
    below: str | None = Field(default=None, max_length=40)   # key of the item that should end up directly below


@router.post("/tickets/{ref}/rank", summary="Move an item within its project's backlog")
async def rank(ctx: Ctx, ref: str, body: RankIn):
    _staff(ctx)
    t = await tickets.resolve(ctx, ref, for_update=True)
    ctx.principal.require("ticket.update", org_id=t.organization_id, project_id=t.project_id)
    if t.sprint_id is not None:
        raise Unprocessable("Only backlog items (not in a sprint) can be ranked")
    items = list((await ctx.db.execute(_backlog_order(_backlog_stmt(ctx, t.project_id)))).scalars())
    if any(i.backlog_rank is None for i in items):
        # First explicit ranking: freeze the current visible order so nothing jumps.
        for n, i in enumerate(items):
            i.backlog_rank = (n + 1) * RANK_STEP
        await ctx.db.flush()
    by_key = {i.key: i for i in items}
    above = by_key.get(body.above) if body.above else None
    below = by_key.get(body.below) if body.below else None
    if (body.above and above is None) or (body.below and below is None):
        raise Unprocessable("Anchor item is not in this backlog")
    before = t.backlog_rank
    if above and below:
        t.backlog_rank = (above.backlog_rank + below.backlog_rank) / 2   # type: ignore[operator]
    elif above:
        t.backlog_rank = above.backlog_rank + RANK_STEP   # type: ignore[operator]
    elif below:
        t.backlog_rank = below.backlog_rank - RANK_STEP   # type: ignore[operator]
    else:
        raise Unprocessable("Give 'above' and/or 'below'")
    await ctx.db.flush()
    await audit(ctx.db, actor_id=ctx.principal.user_id, actor_kind="staff", action="ticket.rank", entity_type="ticket",
                entity_id=t.id, organization_id=t.organization_id, before={"rank": before},
                after={"rank": t.backlog_rank}, ip=ctx.ip)
    return {"key": t.key, "backlog_rank": t.backlog_rank}


# ----------------------------------------------------------------------- bulk

class BulkSet(_In):
    assignee_id: UUID | None = None
    clear_assignee: bool = False
    priority: Priority | None = None
    sprint_id: UUID | None = None
    remove_from_sprint: bool = False
    labels_add: list[str] = Field(default_factory=list, max_length=10)
    labels_remove: list[str] = Field(default_factory=list, max_length=10)


class BulkTransition(_In):
    to_status: Status
    reason: str | None = Field(default=None, max_length=10_000)


class BulkIn(_In):
    keys: list[str] = Field(min_length=1, max_length=100)
    set: BulkSet | None = None
    transition: BulkTransition | None = None


@router.post("/tickets/bulk", summary="Apply one change to many items; each item is checked and audited separately")
async def bulk(ctx: Ctx, body: BulkIn):
    _staff(ctx)
    if (body.set is None) == (body.transition is None):
        raise Unprocessable("Give either 'set' or 'transition'")
    results = []
    for key in dict.fromkeys(k.strip().upper() for k in body.keys):
        try:
            async with ctx.db.begin_nested():
                if body.set is not None:
                    await _bulk_set(ctx, key, body.set)
                else:
                    tr = body.transition
                    assert tr is not None
                    t = await tickets.resolve(ctx, key, for_update=True)
                    await transition(ctx, t, tr.to_status, TransitionInput(reason=tr.reason, fields={}))
            results.append({"key": key, "ok": True})
        except (AppError, ValueError) as e:
            results.append({"key": key, "ok": False, "error": e.detail if isinstance(e, AppError) else str(e)})
    return {"succeeded": sum(r["ok"] for r in results), "failed": sum(not r["ok"] for r in results),
            "results": results}


async def _bulk_set(ctx: Ctx, key: str, s: BulkSet) -> None:
    t = await tickets.resolve(ctx, key)
    changes: dict[str, Any] = {"version": t.version}
    if s.assignee_id or s.clear_assignee:
        changes["assignee_id"] = None if s.clear_assignee else s.assignee_id
    if s.priority:
        changes["priority"] = s.priority
    if s.sprint_id or s.remove_from_sprint:
        changes["sprint_id"] = None if s.remove_from_sprint else s.sprint_id
    if s.labels_add or s.labels_remove:
        add = sc._labels(s.labels_add)
        drop = set(sc._labels(s.labels_remove))
        changes["labels"] = [x for x in dict.fromkeys(list(t.labels) + add) if x not in drop]
    if len(changes) == 1:
        raise Unprocessable("Nothing to change")
    await tickets.update(ctx, key, sc.TicketUpdateStaff(**changes))


# --------------------------------------------------------------- time logging

class WorkLogIn(_In):
    work_date: dt.date
    minutes: int = Field(ge=1, le=1440)
    note: str = Field(default="", max_length=2000)


async def _loggable(ctx: Ctx, ref: str, perm: str) -> Ticket:
    _staff(ctx)
    t = await tickets.resolve(ctx, ref)
    ctx.principal.require(perm, org_id=t.organization_id, project_id=t.project_id)
    return t


@router.get("/tickets/{ref}/worklogs", summary="Time logged on an item (staff only)")
async def list_worklogs(ctx: Ctx, ref: str):
    t = await _loggable(ctx, ref, "ticket.read_internal")
    rows = (await ctx.db.execute(text("""
        SELECT w.id, w.user_id, u.display_name AS user_name, w.work_date, w.minutes, w.note, w.created_at
          FROM work_logs w JOIN users u ON u.id = w.user_id
         WHERE w.ticket_id = :t ORDER BY w.work_date DESC, w.created_at DESC"""), {"t": t.id})).mappings()
    items = [dict(r) for r in rows]
    return {"total_minutes": sum(i["minutes"] for i in items), "entries": items}


@router.post("/tickets/{ref}/worklogs", status_code=status.HTTP_201_CREATED)
async def add_worklog(ctx: Ctx, ref: str, body: WorkLogIn):
    t = await _loggable(ctx, ref, "ticket.update")
    today = dt.date.today()
    if body.work_date > today:
        raise Unprocessable("Time cannot be logged in the future")
    if (today - body.work_date).days > 60:
        raise Unprocessable("Time older than 60 days must be corrected by an administrator")
    day_total = (await ctx.db.execute(text(
        "SELECT coalesce(sum(minutes), 0) FROM work_logs WHERE user_id = :u AND work_date = :d"),
        {"u": ctx.principal.user_id, "d": body.work_date})).scalar_one()
    if day_total + body.minutes > 1440:
        raise Unprocessable("More than 24 hours logged on one day")
    wid = (await ctx.db.execute(text("""
        INSERT INTO work_logs (ticket_id, organization_id, user_id, work_date, minutes, note)
        VALUES (:t, :o, :u, :d, :m, :n) RETURNING id"""),
        {"t": t.id, "o": t.organization_id, "u": ctx.principal.user_id, "d": body.work_date,
         "m": body.minutes, "n": clean_text(body.note)})).scalar_one()
    await audit(ctx.db, actor_id=ctx.principal.user_id, actor_kind="staff", action="worklog.create",
                entity_type="work_log", entity_id=wid, organization_id=t.organization_id,
                after={"ticket": t.key, "date": body.work_date.isoformat(), "minutes": body.minutes}, ip=ctx.ip)
    return {"id": wid}


@router.delete("/worklogs/{wid}", status_code=204, response_model=None, summary="Delete your own time entry")
async def delete_worklog(ctx: Ctx, wid: UUID) -> None:
    _staff(ctx)
    row = (await ctx.db.execute(text("SELECT user_id, organization_id, ticket_id, work_date, minutes FROM work_logs "
                                     "WHERE id = :w"), {"w": wid})).mappings().first()
    if row is None:
        raise NotFound()
    if row["user_id"] != ctx.principal.user_id:
        raise Forbidden("You can only delete your own time entries")
    await ctx.db.execute(text("DELETE FROM work_logs WHERE id = :w"), {"w": wid})
    await audit(ctx.db, actor_id=ctx.principal.user_id, actor_kind="staff", action="worklog.delete",
                entity_type="work_log", entity_id=wid, organization_id=row["organization_id"],
                before={"date": row["work_date"].isoformat(), "minutes": row["minutes"]}, ip=ctx.ip)


@router.get("/reports/time", summary="Time report grouped by person, item, customer or project (CSV with format=csv)")
async def time_report(ctx: Ctx, date_from: dt.date = Query(alias="from"), date_to: dt.date = Query(alias="to"),
                      group_by: Literal["user", "ticket", "organization", "project"] = "user",
                      project_id: UUID | None = None, mine: bool = False,
                      format: Literal["json", "csv"] = "json"):  # noqa: A002
    _staff(ctx)
    if not mine:
        ctx.principal.require("report.time")   # other people's hours: managers and auditors only
    if date_to < date_from or (date_to - date_from).days > 366:
        raise Unprocessable("Choose a range of at most one year")
    label = {"user": "u.display_name", "ticket": "t.key || ' ' || t.title", "organization": "o.name",
             "project": "p.name"}[group_by]
    # `label` is one of four fixed SQL expressions selected by a validated Literal, never user text.
    sql = ("SELECT " + label + """ AS name, sum(w.minutes) AS minutes, count(*) AS entries
          FROM work_logs w JOIN users u ON u.id = w.user_id JOIN tickets t ON t.id = w.ticket_id
          JOIN organizations o ON o.id = w.organization_id JOIN projects p ON p.id = t.project_id
         WHERE w.work_date BETWEEN :f AND :t
           AND (CAST(:p AS uuid) IS NULL OR t.project_id = :p)
           AND (:mine = false OR w.user_id = :me)
         GROUP BY 1 ORDER BY 2 DESC""")  # noqa: S608
    rows = (await ctx.db.execute(text(sql), {"f": date_from, "t": date_to, "p": project_id, "mine": mine,
                                             "me": ctx.principal.user_id})).mappings()
    data = [{"name": r["name"], "hours": round(r["minutes"] / 60, 2), "entries": r["entries"]} for r in rows]
    if format == "csv":
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow([group_by, "hours", "entries"])
        for d in data:
            name = str(d["name"])
            w.writerow(["'" + name if name[:1] in "=+-@\t\r" else name, d["hours"], d["entries"]])
        return Response(buf.getvalue(), media_type="text/csv",
                        headers={"Content-Disposition": f'attachment; filename="time-{date_from}-{date_to}.csv"'})
    return {"from": date_from, "to": date_to, "group_by": group_by,
            "total_hours": round(sum(d["hours"] for d in data), 2), "rows": data}

