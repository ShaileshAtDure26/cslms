"""Support triage workspace API (TRI-01..05)."""

from __future__ import annotations

from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import case, func, literal_column, nulls_last

from app.core.principal import Ctx
from app.models import CUSTOMER_TYPES, Organization, Priority, Severity, Status, Ticket
from app.modules.tickets import service as tickets

router = APIRouter(prefix="/api/v1", tags=["triage"])

QUEUE_STATES = (Status.new, Status.triaged, Status.reopened)
_TIER_RANK = {"enterprise": 0, "premium": 1, "standard": 2, "basic": 3}
_SEV_RANK = {Severity.critical: 0, Severity.high: 1, Severity.medium: 2, Severity.low: 3}

# TRI-02: suggested priority from severity x tier. Suggestion only — never applied automatically.
_SUGGEST: dict[Severity, dict[str, Priority]] = {
    Severity.critical: {"enterprise": Priority.p1, "premium": Priority.p1, "standard": Priority.p1, "basic": Priority.p2},
    Severity.high:     {"enterprise": Priority.p1, "premium": Priority.p2, "standard": Priority.p2, "basic": Priority.p3},
    Severity.medium:   {"enterprise": Priority.p2, "premium": Priority.p3, "standard": Priority.p3, "basic": Priority.p3},
    Severity.low:      {"enterprise": Priority.p3, "premium": Priority.p4, "standard": Priority.p4, "basic": Priority.p4},
}


def suggest_priority(severity: Severity | None, tier: str) -> Priority | None:
    return _SUGGEST[severity].get(tier, Priority.p3) if severity else None


@router.get("/triage/queue", summary="TRI-01: ordered by SLA proximity, client tier, severity, age")
async def triage_queue(ctx: Ctx, unassigned_only: bool = False, project_id: UUID | None = None,
                       state: list[Literal["new", "triaged", "reopened"]] | None = Query(default=None),
                       limit: int = Query(default=50, ge=1, le=100)):
    p = ctx.principal
    p.require("ticket.triage")
    states = [Status(s) for s in state] if state else list(QUEUE_STATES)
    tier_rank = case(_TIER_RANK, value=Organization.tenant_tier, else_=4)
    sev_rank = case(_SEV_RANK, value=Ticket.severity, else_=-1)  # unset first
    stmt = (tickets.scoped_select(ctx)
            .add_columns(Organization.name, Organization.tenant_tier)
            .join(Organization, Organization.id == Ticket.organization_id)
            .where(Ticket.status.in_(states), Ticket.type.in_(CUSTOMER_TYPES))   # intake only
            .order_by(nulls_last(Ticket.sla_due_at.asc()), tier_rank, sev_rank, Ticket.created_at)
            .limit(limit))
    if unassigned_only:
        stmt = stmt.where(Ticket.assignee_id.is_(None))
    if project_id:
        stmt = stmt.where(Ticket.project_id == project_id)
    out = []
    for t, org_name, tier in (await ctx.db.execute(stmt)).all():
        item = (await tickets.staff_out(ctx, t)).model_dump(mode="json")
        item.update(organization_name=org_name, tenant_tier=tier,
                    suggested_priority=(sp.value if (sp := suggest_priority(t.severity, tier)) else None))
        out.append(item)
    return out


class SimilarRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    title: str = Field(min_length=3, max_length=255)
    description: str = Field(default="", max_length=5000)
    limit: int = Field(default=5, ge=1, le=20)


async def _similar(ctx: Ctx, title: str, description: str, *, org_id: UUID | None, exclude: UUID | None,
                   limit: int) -> list[dict]:
    """TRI-03: trigram title similarity + full-text match, inside the caller's scope only."""
    q = (title + " " + description[:500]).strip()
    tsq = func.plainto_tsquery("english", q)
    sim = func.similarity(Ticket.title, title)
    rank = func.ts_rank(literal_column("tickets.search_vector"), tsq)
    score = (sim * 0.7 + func.least(rank, 1.0) * 0.3).label("score")
    stmt = (tickets.scoped_select(ctx).add_columns(score)
            .where((sim > 0.2) | literal_column("tickets.search_vector").op("@@")(tsq))
            .where(Ticket.status != Status.duplicate)
            .order_by(score.desc()).limit(limit))
    if org_id:
        stmt = stmt.where(Ticket.organization_id == org_id)
    if exclude:
        stmt = stmt.where(Ticket.id != exclude)
    rows = (await ctx.db.execute(stmt)).all()
    cust = ctx.principal.is_customer
    return [{"id": t.id, "key": t.key, "title": t.title, "score": round(float(s), 3),
             **({"stage": tickets.CUSTOMER_STAGE[t.status]} if cust else {"status": t.status.value})}
            for t, s in rows]


@router.post("/tickets/similar", summary="Similar items before submitting (portal) or while triaging")
async def similar(ctx: Ctx, body: SimilarRequest):
    return await _similar(ctx, body.title, body.description, org_id=None, exclude=None, limit=body.limit)


@router.get("/tickets/{ref}/duplicates", summary="TRI-03: duplicate candidates within the same customer")
async def duplicate_candidates(ctx: Ctx, ref: str, limit: int = Query(default=10, ge=1, le=20)):
    t = await tickets.resolve(ctx, ref)
    ctx.principal.require("ticket.triage", org_id=t.organization_id, project_id=t.project_id)
    return await _similar(ctx, t.title, t.description, org_id=t.organization_id, exclude=t.id, limit=limit)
