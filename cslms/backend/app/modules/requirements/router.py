"""Requirements & impact analysis (REQ-01..05).

Risk score (REQ-04), 0-100, deterministic and explainable:
    schema change            +25
    API breaking change      +35
    security impact          none 0 · low 10 · medium 20 · high 35
    new 3rd-party deps       +5 each, max +20
REQ-05: score > 50 OR breaking change => the item must pass the CCB. When an
architect marks the analysis complete on an ``in_analysis`` item that meets
the threshold, it is routed to ``pending_ccb`` automatically.
"""

from __future__ import annotations

import datetime as dt
from collections import deque
from decimal import Decimal
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, status
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from app.core.audit import audit
from app.core.errors import Conflict, NotFound, Unprocessable
from app.core.principal import Ctx
from app.core.sanitize import clean_text
from app.models import Status, Ticket
from app.modules.tickets import service as tickets
from app.modules.workflow.fsm import RISK_CCB_THRESHOLD, TransitionInput
from app.modules.workflow.service import transition

router = APIRouter(prefix="/api/v1/tickets", tags=["requirements"])

SECURITY_POINTS = {"none": 0, "low": 10, "medium": 20, "high": 35}


def risk_score(*, schema_change: bool, api_breaking_change: bool, security_impact: str, new_deps: int) -> int:
    score = (25 if schema_change else 0) + (35 if api_breaking_change else 0)
    score += SECURITY_POINTS[security_impact] + min(max(new_deps, 0) * 5, 20)
    return min(score, 100)


def needs_ccb(score: int, breaking: bool) -> bool:
    return breaking or score > RISK_CCB_THRESHOLD


class _In(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class RequirementIn(_In):
    version: int | None = None                    # required when updating an existing spec
    technical_spec: str = Field(default="", max_length=100_000)
    affected_services: list[str] = Field(default_factory=list, max_length=50)
    schema_change: bool = False
    api_breaking_change: bool = False
    security_impact: Literal["none", "low", "medium", "high"] = "none"
    new_third_party_deps: int = Field(default=0, ge=0, le=100)
    rollback_plan: str = Field(default="", max_length=20_000)
    deployment_window_start: dt.datetime | None = None
    deployment_window_end: dt.datetime | None = None
    is_complete: bool = False

    @field_validator("technical_spec", "rollback_plan")
    @classmethod
    def _clean(cls, v: str) -> str:
        return clean_text(v)

    @field_validator("affected_services")
    @classmethod
    def _services(cls, v: list[str]) -> list[str]:
        out = sorted({clean_text(s)[:100] for s in v if s.strip()})
        return out

    @model_validator(mode="after")
    def _window(self) -> RequirementIn:
        s, e = self.deployment_window_start, self.deployment_window_end
        if (s is None) != (e is None):
            raise ValueError("deployment window needs both start and end")
        if s and e and e <= s:
            raise ValueError("deployment window end must be after start")
        if self.is_complete and (not self.technical_spec or not self.rollback_plan):
            raise ValueError("a complete analysis needs a technical spec and a rollback plan")
        return self


class EstimateItem(_In):
    discipline: Literal["development", "qa", "devops", "documentation"]
    hours: Decimal = Field(ge=0, le=100_000)
    points: Decimal = Field(default=Decimal(0), ge=0, le=1000)


class EstimatesIn(_In):
    items: list[EstimateItem] = Field(min_length=1, max_length=4)


class LinkIn(_In):
    target: str = Field(min_length=3, max_length=40)       # key or id
    link_type: Literal["parent_of", "blocks", "relates_to", "implements", "derived_from"]


_SPEC_SQL = (
    "SELECT technical_spec, affected_services, schema_change, api_breaking_change,"
    " security_impact::text AS security_impact, new_third_party_deps, risk_score, rollback_plan,"
    " deployment_window_start, deployment_window_end, is_complete, version, author_id, updated_at"
    " FROM requirement_specs WHERE ticket_id = :t")


async def _staff_ticket(ctx: Ctx, ref: str, perm: str) -> Ticket:
    t = await tickets.resolve(ctx, ref, for_update=perm != "ticket.read_internal")
    p = ctx.principal
    # Cannot see internals at all -> 404 (AUTH-03); can see but lacks this specific right -> 403.
    if p.is_customer or not p.has("ticket.read_internal", org_id=t.organization_id, project_id=t.project_id):
        raise NotFound()
    p.require(perm, org_id=t.organization_id, project_id=t.project_id)
    return t


@router.get("/{ref}/requirement")
async def get_requirement(ctx: Ctx, ref: str):
    t = await _staff_ticket(ctx, ref, "ticket.read_internal")
    row = (await ctx.db.execute(text(_SPEC_SQL),
                                {"t": t.id})).mappings().first()
    est = (await ctx.db.execute(text("SELECT discipline::text AS discipline, hours, points FROM effort_estimates "
                                     "WHERE ticket_id = :t ORDER BY discipline"), {"t": t.id})).mappings().all()
    return {"ticket_id": t.id, "spec": dict(row) if row else None, "estimates": [dict(e) for e in est],
            "risk_threshold": RISK_CCB_THRESHOLD}


@router.put("/{ref}/requirement")
async def put_requirement(ctx: Ctx, ref: str, body: RequirementIn):
    p = ctx.principal
    t = await _staff_ticket(ctx, ref, "requirement.manage")
    if t.status in (Status.closed, Status.released, Status.rejected, Status.duplicate):
        raise Unprocessable("The analysis of a finished item can no longer be changed")
    if t.status == Status.pending_ccb:
        # Votes bind to what the board reviewed: changing it requires sending the item back to analysis,
        # which withdraws the open review (a new review opens on re-submission).
        raise Conflict("The analysis is under CCB review and locked; send the item back to In Analysis to change it")
    score = risk_score(schema_change=body.schema_change, api_breaking_change=body.api_breaking_change,
                       security_impact=body.security_impact, new_deps=body.new_third_party_deps)
    params = {**body.model_dump(exclude={"version"}), "t": t.id, "a": p.user_id, "score": score}
    existing = (await ctx.db.execute(text("SELECT version FROM requirement_specs WHERE ticket_id = :t FOR UPDATE"),
                                     {"t": t.id})).scalar_one_or_none()
    if existing is None:
        await ctx.db.execute(text("""
            INSERT INTO requirement_specs (ticket_id, author_id, technical_spec, affected_services, schema_change,
                api_breaking_change, security_impact, new_third_party_deps, risk_score, rollback_plan,
                deployment_window_start, deployment_window_end, is_complete)
            VALUES (:t, :a, :technical_spec, :affected_services, :schema_change, :api_breaking_change,
                CAST(:security_impact AS security_impact), :new_third_party_deps, :score, :rollback_plan,
                :deployment_window_start, :deployment_window_end, :is_complete)"""), params)
    else:
        if body.version != existing:
            raise Conflict("The analysis was changed by someone else; reload and retry (optimistic lock)")
        await ctx.db.execute(text("""
            UPDATE requirement_specs SET technical_spec = :technical_spec, affected_services = :affected_services,
                schema_change = :schema_change, api_breaking_change = :api_breaking_change,
                security_impact = CAST(:security_impact AS security_impact),
                new_third_party_deps = :new_third_party_deps, risk_score = :score, rollback_plan = :rollback_plan,
                deployment_window_start = :deployment_window_start, deployment_window_end = :deployment_window_end,
                is_complete = :is_complete, version = version + 1, author_id = :a
             WHERE ticket_id = :t"""), params)

    t.arch_risk_score = score
    t.is_breaking_change = body.api_breaking_change
    await ctx.db.flush()
    await audit(ctx.db, actor_id=p.user_id, actor_kind=p.kind, action="requirement.save", entity_type="ticket",
                entity_id=t.id, organization_id=t.organization_id,
                after={"risk_score": score, "breaking": body.api_breaking_change, "complete": body.is_complete},
                ip=ctx.ip)

    routed = False
    if body.is_complete and t.status == Status.in_analysis and needs_ccb(score, body.api_breaking_change):
        await transition(ctx, t, Status.pending_ccb,
                         TransitionInput(reason=f"Auto-routed to CCB (REQ-05): risk {score}"
                                                f"{', breaking change' if body.api_breaking_change else ''}"),
                         system_actor=True)
        routed = True
    result = await get_requirement(ctx, str(t.id))
    result["routed_to_ccb"] = routed
    return result


@router.put("/{ref}/estimates")
async def put_estimates(ctx: Ctx, ref: str, body: EstimatesIn):
    p = ctx.principal
    t = await _staff_ticket(ctx, ref, "requirement.manage")
    if len({i.discipline for i in body.items}) != len(body.items):
        raise Unprocessable("Each discipline may appear once")
    for i in body.items:
        await ctx.db.execute(text("""
            INSERT INTO effort_estimates (ticket_id, discipline, hours, points, estimated_by)
            VALUES (:t, CAST(:d AS estimate_discipline), :h, :p, :u)
            ON CONFLICT (ticket_id, discipline) DO UPDATE
               SET hours = EXCLUDED.hours, points = EXCLUDED.points, estimated_by = EXCLUDED.estimated_by,
                   updated_at = clock_timestamp()"""),
            {"t": t.id, "d": i.discipline, "h": i.hours, "p": i.points, "u": p.user_id})
    total = (await ctx.db.execute(text("SELECT COALESCE(sum(points), 0) FROM effort_estimates WHERE ticket_id = :t"),
                                  {"t": t.id})).scalar_one()
    t.story_points = total
    await ctx.db.flush()
    await audit(ctx.db, actor_id=p.user_id, actor_kind=p.kind, action="requirement.estimate", entity_type="ticket",
                entity_id=t.id, organization_id=t.organization_id,
                after={i.discipline: {"hours": str(i.hours), "points": str(i.points)} for i in body.items}, ip=ctx.ip)
    return (await get_requirement(ctx, str(t.id)))["estimates"]


# ------------------------------------------------------- dependency graph --

@router.post("/{ref}/links", status_code=status.HTTP_201_CREATED)
async def add_link(ctx: Ctx, ref: str, body: LinkIn):
    p = ctx.principal
    src = await _staff_ticket(ctx, ref, "ticket.update")
    dst = await tickets.resolve(ctx, body.target)
    p.require("ticket.update", org_id=dst.organization_id, project_id=dst.project_id)
    if src.id == dst.id:
        raise Unprocessable("An item cannot link to itself")
    try:
        async with ctx.db.begin_nested():
            lid = (await ctx.db.execute(text("""
                INSERT INTO ticket_links (source_id, target_id, link_type, created_by)
                VALUES (:s, :d, CAST(:lt AS link_type), :u) RETURNING id"""),
                {"s": src.id, "d": dst.id, "lt": body.link_type, "u": p.user_id})).scalar_one()
    except IntegrityError as e:
        msg = "Links between different customer organizations are not allowed" if "customer" in str(e.orig) \
            else "This link already exists"
        raise Conflict(msg) from None
    await audit(ctx.db, actor_id=p.user_id, actor_kind=p.kind, action="link.create", entity_type="ticket",
                entity_id=src.id, organization_id=src.organization_id,
                after={"target": dst.key, "type": body.link_type}, ip=ctx.ip)
    return {"id": lid, "source": src.key, "target": dst.key, "link_type": body.link_type}


@router.delete("/{ref}/links/{link_id}", status_code=204, response_model=None)
async def delete_link(ctx: Ctx, ref: str, link_id: UUID) -> None:
    src = await _staff_ticket(ctx, ref, "ticket.update")
    res = await ctx.db.execute(text("DELETE FROM ticket_links WHERE id = :id AND (source_id = :t OR target_id = :t) "
                                    "RETURNING id"), {"id": link_id, "t": src.id})
    if res.first() is None:
        raise NotFound()
    await audit(ctx.db, actor_id=ctx.principal.user_id, actor_kind=ctx.principal.kind, action="link.delete",
                entity_type="ticket", entity_id=src.id, organization_id=src.organization_id,
                before={"link_id": str(link_id)}, ip=ctx.ip)


@router.get("/{ref}/graph", summary="REQ-03 upstream/downstream dependency graph (links + hierarchy)")
async def graph(ctx: Ctx, ref: str, depth: int = 2):
    root = await _staff_ticket(ctx, ref, "ticket.read_internal")
    depth = max(1, min(depth, 4))
    nodes: dict[UUID, Ticket] = {root.id: root}
    edges: set[tuple[UUID, UUID, str]] = set()
    frontier = deque([(root.id, 0)])
    while frontier and len(nodes) < 200:
        nid, d = frontier.popleft()
        if d >= depth:
            continue
        rows = (await ctx.db.execute(text("""
            SELECT source_id, target_id, link_type::text AS lt FROM ticket_links WHERE source_id = :n OR target_id = :n
            UNION ALL SELECT parent_id, id, 'parent_of' FROM tickets WHERE id = :n AND parent_id IS NOT NULL
            UNION ALL SELECT id AS source_id, :n AS target_id, 'child_of' FROM tickets WHERE parent_id = :n"""),
            {"n": nid})).all()
        nxt = set()
        for s, tgt, lt in rows:
            if lt == "child_of":
                s, tgt, lt = tgt, s, "parent_of"
            edges.add((s, tgt, lt))
            nxt.update({s, tgt} - nodes.keys())
        if nxt:
            # Only nodes the caller may see are expanded/returned (scoped select).
            visible = (await ctx.db.execute(tickets.scoped_select(ctx).where(Ticket.id.in_(nxt)))).scalars().all()
            for v in visible:
                nodes[v.id] = v
                frontier.append((v.id, d + 1))
    return {
        "root": root.key,
        "nodes": [{"id": n.id, "key": n.key, "title": n.title, "type": n.type.value, "status": n.status.value,
                   "organization_id": n.organization_id, "risk": n.arch_risk_score} for n in nodes.values()],
        "edges": [{"source": s, "target": tg, "type": lt} for s, tg, lt in sorted(edges, key=str)
                  if s in nodes and tg in nodes],
    }

