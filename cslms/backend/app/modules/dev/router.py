"""Agile delivery: sprints, boards, hierarchy rules, metrics (DEV-01, DEV-02, DEV-06).

Boards never own state: every column is a set of FSM statuses, and moving a
card means calling the normal transition endpoint (DEV-01 "mapped strictly
to underlying state machine statuses").
"""

from __future__ import annotations

import datetime as dt
import json
from decimal import Decimal
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Query, status
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from app.core.audit import audit
from app.core.errors import Conflict, NotFound, Unprocessable
from app.core.principal import Ctx
from app.core.sanitize import clean_text
from app.models import Status, Ticket
from app.modules.tickets import service as tickets

router = APIRouter(prefix="/api/v1", tags=["agile"])

DONE = (Status.resolved, Status.in_verification, Status.verified, Status.released, Status.closed)
DONE_SQL = [s.value for s in DONE]

class _In(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class SprintIn(_In):
    name: str = Field(min_length=1, max_length=100)
    goal: str = Field(default="", max_length=2000)
    starts_on: dt.date
    ends_on: dt.date

    @model_validator(mode="after")
    def _range(self) -> SprintIn:
        if self.ends_on < self.starts_on:
            raise ValueError("ends_on must not be before starts_on")
        if (self.ends_on - self.starts_on).days > 60:
            raise ValueError("sprints longer than 60 days are not supported")
        return self


class SprintState(_In):
    state: Literal["active", "completed"]


class Column(_In):
    name: str = Field(min_length=1, max_length=50)
    statuses: list[Status] = Field(min_length=1)


class BoardIn(_In):
    name: str = Field(min_length=1, max_length=100)
    kind: Literal["scrum", "kanban"]
    columns: list[Column] = Field(min_length=1, max_length=12)

    @model_validator(mode="after")
    def _unique(self) -> BoardIn:
        seen: set[Status] = set()
        for c in self.columns:
            dup = seen & set(c.statuses)
            if dup:
                raise ValueError(f"status {sorted(d.value for d in dup)} is mapped to more than one column")
            seen |= set(c.statuses)
        return self


DEFAULT_COLUMNS = [
    {"name": "To do", "statuses": ["triaged", "assigned", "reopened"]},
    {"name": "In progress", "statuses": ["in_progress"]},
    {"name": "Blocked", "statuses": ["blocked", "waiting_for_reporter"]},
    {"name": "In review / QA", "statuses": ["resolved", "in_verification"]},
    {"name": "Done", "statuses": ["verified", "released", "closed"]},
]


async def _project(ctx: Ctx, project_id: UUID, perm: str) -> None:
    ctx.principal.require(perm, project_id=project_id)
    pids = ctx.principal.project_ids
    if ctx.principal.is_customer or (pids is not None and project_id not in pids):
        raise NotFound()
    if not (await ctx.db.execute(text("SELECT 1 FROM projects WHERE id = :p"), {"p": project_id})).first():
        raise NotFound()


# ---------------------------------------------------------------- sprints --

@router.post("/projects/{project_id}/sprints", status_code=status.HTTP_201_CREATED)
async def create_sprint(ctx: Ctx, project_id: UUID, body: SprintIn):
    await _project(ctx, project_id, "dev.manage")
    try:
        sid = (await ctx.db.execute(text("""
            INSERT INTO sprints (project_id, name, goal, starts_on, ends_on) VALUES (:p, :n, :g, :s, :e) RETURNING id"""),
            {"p": project_id, "n": clean_text(body.name), "g": clean_text(body.goal), "s": body.starts_on,
             "e": body.ends_on})).scalar_one()
    except IntegrityError:
        raise Conflict("A sprint with this name already exists") from None
    return {"id": sid, "state": "planned", **body.model_dump(mode="json")}


@router.get("/projects/{project_id}/sprints")
async def list_sprints(ctx: Ctx, project_id: UUID):
    await _project(ctx, project_id, "ticket.read_internal")
    rows = (await ctx.db.execute(text("""
        SELECT s.id, s.name, s.goal, s.starts_on, s.ends_on, s.state,
               COALESCE(sum(t.story_points), 0) AS committed_points,
               COALESCE(sum(t.story_points) FILTER (WHERE t.status::text = ANY(:done)), 0) AS done_points,
               count(t.id) AS items
          FROM sprints s LEFT JOIN tickets t ON t.sprint_id = s.id
         WHERE s.project_id = :p GROUP BY s.id ORDER BY s.starts_on DESC"""),
        {"p": project_id, "done": DONE_SQL})).mappings().all()
    return [dict(r) for r in rows]


@router.post("/sprints/{sprint_id}/state")
async def set_sprint_state(ctx: Ctx, sprint_id: UUID, body: SprintState):
    row = (await ctx.db.execute(text("SELECT project_id, state FROM sprints WHERE id = :s FOR UPDATE"),
                                {"s": sprint_id})).mappings().first()
    if row is None:
        raise NotFound()
    await _project(ctx, row["project_id"], "dev.manage")
    order = {"planned": 0, "active": 1, "completed": 2}
    if order[body.state] != order[row["state"]] + 1:
        raise Unprocessable(f"A {row['state']} sprint cannot become {body.state}")
    try:
        await ctx.db.execute(text("UPDATE sprints SET state = :st WHERE id = :s"), {"st": body.state, "s": sprint_id})
        await ctx.db.flush()
    except IntegrityError:
        raise Conflict("Another sprint is already active in this project") from None
    moved = 0
    if body.state == "completed":
        # Unfinished work rolls back to the backlog (velocity counts only completed points).
        res = await ctx.db.execute(text("""UPDATE tickets SET sprint_id = NULL
                                           WHERE sprint_id = :s AND NOT (status::text = ANY(:done))"""),
                                   {"s": sprint_id, "done": DONE_SQL})
        moved = res.rowcount or 0
    await audit(ctx.db, actor_id=ctx.principal.user_id, actor_kind="staff", action=f"sprint.{body.state}",
                entity_type="sprint", entity_id=sprint_id, organization_id=None, after={"unfinished_returned": moved},
                ip=ctx.ip)
    return {"id": sprint_id, "state": body.state, "unfinished_returned_to_backlog": moved}


@router.get("/sprints/{sprint_id}/burndown", summary="DEV-06 sprint burn-down (story points)")
async def burndown(ctx: Ctx, sprint_id: UUID):
    sp = (await ctx.db.execute(text("SELECT project_id, name, starts_on, ends_on, state FROM sprints WHERE id = :s"),
                               {"s": sprint_id})).mappings().first()
    if sp is None:
        raise NotFound()
    await _project(ctx, sp["project_id"], "ticket.read_internal")
    items = (await ctx.db.execute(text("""
        SELECT t.id, COALESCE(t.story_points, 0) AS pts,
               (SELECT min(tr.created_at) FROM ticket_transitions tr
                 WHERE tr.ticket_id = t.id AND tr.to_status::text = ANY(:done)) AS done_at
          FROM tickets t WHERE t.sprint_id = :s"""), {"s": sprint_id, "done": DONE_SQL})).mappings().all()
    committed = sum(Decimal(i["pts"]) for i in items)
    days = (sp["ends_on"] - sp["starts_on"]).days + 1
    series = []
    for n in range(days):
        day = sp["starts_on"] + dt.timedelta(days=n)
        end_of_day = dt.datetime.combine(day + dt.timedelta(days=1), dt.time(0), tzinfo=dt.UTC)
        burned = sum(Decimal(i["pts"]) for i in items if i["done_at"] and i["done_at"] < end_of_day)
        ideal = committed - committed * Decimal(n) / Decimal(max(days - 1, 1))
        series.append({"date": day.isoformat(), "remaining": float(committed - burned),
                       "ideal": float(round(ideal, 1)), "future": day > dt.date.today()})
    return {"sprint": sp["name"], "state": sp["state"], "committed": float(committed), "series": series}


@router.get("/projects/{project_id}/velocity", summary="DEV-06 completed points per sprint")
async def velocity(ctx: Ctx, project_id: UUID, last: int = Query(default=6, ge=1, le=24)):
    await _project(ctx, project_id, "ticket.read_internal")
    rows = (await ctx.db.execute(text("""
        SELECT s.id, s.name, s.ends_on,
               COALESCE(sum(t.story_points) FILTER (WHERE t.status::text = ANY(:done)), 0) AS completed
          FROM sprints s LEFT JOIN tickets t ON t.sprint_id = s.id
         WHERE s.project_id = :p AND s.state = 'completed'
         GROUP BY s.id ORDER BY s.ends_on DESC LIMIT :n"""),
        {"p": project_id, "done": DONE_SQL, "n": last})).mappings().all()
    sprints = [{"sprint": r["name"], "ends_on": r["ends_on"], "completed": float(r["completed"])}
               for r in reversed(rows)]
    avg = round(sum(s["completed"] for s in sprints) / len(sprints), 1) if sprints else 0.0
    return {"sprints": sprints, "average": avg}


@router.get("/tickets/{ref}/progress", summary="DEV-06 epic/story roll-up over all descendants")
async def progress(ctx: Ctx, ref: str):
    t = await tickets.resolve(ctx, ref)
    ctx.principal.require("ticket.read_internal", org_id=t.organization_id, project_id=t.project_id, hide=True)
    row = (await ctx.db.execute(text("""
        WITH RECURSIVE tree AS (
            SELECT id, status, story_points, 0 AS depth FROM tickets WHERE parent_id = :t
            UNION ALL
            SELECT c.id, c.status, c.story_points, tree.depth + 1 FROM tickets c JOIN tree ON c.parent_id = tree.id
             WHERE tree.depth < 5)
        SELECT count(*) AS items, count(*) FILTER (WHERE status::text = ANY(:done)) AS done_items,
               COALESCE(sum(story_points), 0) AS points,
               COALESCE(sum(story_points) FILTER (WHERE status::text = ANY(:done)), 0) AS done_points
          FROM tree"""), {"t": t.id, "done": DONE_SQL})).mappings().one()
    pct = round(100 * float(row["done_points"]) / float(row["points"]), 1) if row["points"] else (
        round(100 * row["done_items"] / row["items"], 1) if row["items"] else 0.0)
    return {**dict(row), "percent": pct}


# ----------------------------------------------------------------- boards --

@router.post("/projects/{project_id}/boards", status_code=status.HTTP_201_CREATED)
async def create_board(ctx: Ctx, project_id: UUID, body: BoardIn | None = None):
    await _project(ctx, project_id, "dev.manage")
    body = body or BoardIn(name="Delivery board", kind="scrum", columns=[Column(**c) for c in DEFAULT_COLUMNS])
    cols = [{"name": clean_text(c.name), "statuses": [s.value for s in c.statuses]} for c in body.columns]
    try:
        bid = (await ctx.db.execute(text("""INSERT INTO boards (project_id, name, kind, columns)
                                            VALUES (:p, :n, :k, CAST(:c AS jsonb)) RETURNING id"""),
                                    {"p": project_id, "n": clean_text(body.name), "k": body.kind,
                                     "c": json.dumps(cols)})).scalar_one()
    except IntegrityError:
        raise Conflict("A board with this name already exists") from None
    return {"id": bid, "name": body.name, "kind": body.kind, "columns": cols}


@router.get("/projects/{project_id}/boards")
async def list_boards(ctx: Ctx, project_id: UUID):
    await _project(ctx, project_id, "ticket.read_internal")
    rows = (await ctx.db.execute(text("SELECT id, name, kind, columns FROM boards WHERE project_id = :p ORDER BY name"),
                                 {"p": project_id})).mappings().all()
    return [dict(r) for r in rows]


@router.get("/boards/{board_id}", summary="Board with cards; scrum boards show the active (or given) sprint")
async def get_board(ctx: Ctx, board_id: UUID, sprint_id: UUID | None = None, assignee_id: UUID | None = None):
    b = (await ctx.db.execute(text("SELECT id, project_id, name, kind, columns FROM boards WHERE id = :b"),
                              {"b": board_id})).mappings().first()
    if b is None:
        raise NotFound()
    await _project(ctx, b["project_id"], "ticket.read_internal")
    sprint = None
    if b["kind"] == "scrum":
        q = "SELECT id, name, starts_on, ends_on, state FROM sprints WHERE "
        q += "id = :s" if sprint_id else "project_id = :p AND state = 'active'"
        sprint = (await ctx.db.execute(text(q), {"s": sprint_id, "p": b["project_id"]})).mappings().first()
    statuses = [Status(s) for c in b["columns"] for s in c["statuses"]]
    stmt = tickets.scoped_select(ctx).where(Ticket.project_id == b["project_id"], Ticket.status.in_(statuses))
    if b["kind"] == "scrum":
        stmt = stmt.where(Ticket.sprint_id == sprint["id"]) if sprint else stmt.where(text("false"))
    if assignee_id:
        stmt = stmt.where(Ticket.assignee_id == assignee_id)
    cards = (await ctx.db.execute(stmt.order_by(Ticket.priority.desc().nulls_last(), Ticket.updated_at.desc())
                                  .limit(500))).scalars().all()
    by_status: dict[str, list] = {}
    for c in cards:
        by_status.setdefault(c.status.value, []).append(c)
    columns = []
    from app.modules.config import workflow_rules
    rules, _ = await workflow_rules.load(ctx.db, b["project_id"], cached=True)
    for col in b["columns"]:
        items = [tickets.to_staff(ctx, c, rules).model_dump(mode="json") for s in col["statuses"] for c in by_status.get(s, [])]
        columns.append({"name": col["name"], "statuses": col["statuses"], "cards": items,
                        "points": sum(float(i["story_points"] or 0) for i in items)})
    return {"id": b["id"], "name": b["name"], "kind": b["kind"], "project_id": b["project_id"],
            "sprint": dict(sprint) if sprint else None, "columns": columns}

