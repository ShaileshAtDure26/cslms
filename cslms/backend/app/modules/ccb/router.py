"""/api/v1/ccb — queue, reviews, votes, emergency sign-off, freeze windows."""

from __future__ import annotations

import datetime as dt
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, status
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import select, text

from app.core.audit import audit
from app.core.errors import Conflict, NotFound
from app.core.principal import Ctx
from app.core.sanitize import clean_text
from app.models import Ticket
from app.modules.ccb import service as ccb
from app.modules.tickets import service as tickets

router = APIRouter(prefix="/api/v1/ccb", tags=["ccb"])


class _In(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class VoteIn(_In):
    decision: Literal["approve", "reject", "conditional"]
    comment: str = Field(default="", max_length=10_000)
    conditions: str = Field(default="", max_length=10_000)


class EmergencyIn(_In):
    justification: str = Field(min_length=10, max_length=10_000)


class ReviewPatch(_In):
    threshold: Literal["simple_majority", "unanimous"] | None = None
    required_voters: int | None = Field(default=None, ge=1, le=15)
    scheduled_deploy_at: dt.datetime | None = None
    target_environment_id: UUID | None = None


class FreezeIn(_In):
    name: str = Field(min_length=1, max_length=100)
    reason: str = Field(default="", max_length=2000)
    starts_at: dt.datetime
    ends_at: dt.datetime
    environment_id: UUID | None = None

    @model_validator(mode="after")
    def _range(self) -> FreezeIn:
        if self.ends_at <= self.starts_at:
            raise ValueError("ends_at must be after starts_at")
        return self


async def _review_and_ticket(ctx: Ctx, review_id: UUID, *, lock: bool = False,
                             scoped: bool = True) -> tuple[dict, Ticket]:
    if ctx.principal.is_customer:
        raise NotFound()
    review = await ccb.load_review(ctx.db, review_id, lock=lock)       # RLS: staff only
    if review is None:
        raise NotFound()
    # scoped=False: emergency signers (System Administrator, CCB-05) hold no business-data read;
    # they get exactly the one ticket under review, still subject to RLS tenant scope.
    stmt = tickets.scoped_select(ctx) if scoped else select(Ticket)
    t = (await ctx.db.execute(stmt.where(Ticket.id == review["ticket_id"]))).scalar_one_or_none()
    if t is None:
        raise NotFound()
    return review, t


def _voter_role(ctx: Ctx, t: Ticket) -> str:
    roles = ctx.principal.roles_for(org_id=t.organization_id, project_id=t.project_id)
    for r in ("ccb_approver", "engineering_director", "solution_architect"):
        if r in roles:
            return r
    return sorted(roles)[0] if roles else "unknown"


@router.get("/queue", summary="CCB-01: open reviews with impact analysis, risk, rollback plan, window")
async def queue(ctx: Ctx):
    ctx.principal.require("ccb.vote")
    rows = (await ctx.db.execute(text("""
        SELECT r.id AS review_id, r.ticket_id, r.threshold::text AS threshold, r.required_voters,
               r.scheduled_deploy_at, r.opened_at,
               t.key, t.title, t.organization_id, t.project_id, t.arch_risk_score, t.is_breaking_change,
               o.name AS organization_name, s.rollback_plan, s.affected_services, s.deployment_window_start,
               s.deployment_window_end, s.deployment_window_end - s.deployment_window_start AS window_duration,
               (SELECT count(*) FROM ccb_votes v WHERE v.review_id = r.id
                 AND v.voter_role NOT LIKE 'emergency:%') AS votes,
               (SELECT decision::text FROM ccb_votes v WHERE v.review_id = r.id AND v.voter_id = :me
                 AND v.voter_role NOT LIKE 'emergency:%') AS my_vote
          FROM ccb_reviews r JOIN tickets t ON t.id = r.ticket_id JOIN organizations o ON o.id = t.organization_id
          LEFT JOIN requirement_specs s ON s.ticket_id = t.id
         WHERE r.status = 'open' ORDER BY r.scheduled_deploy_at NULLS LAST, r.opened_at"""),
        {"me": ctx.principal.user_id})).mappings().all()
    out = []
    pids = ctx.principal.project_ids
    for r in rows:
        if pids is not None and r["project_id"] not in pids:
            continue
        d = dict(r)
        d["freeze_conflict"] = await ccb.freeze_conflict(ctx.db, r["scheduled_deploy_at"], d.pop("window_duration"),
                                                         None)
        out.append(d)
    return out


@router.get("/reviews/{review_id}")
async def get_review(ctx: Ctx, review_id: UUID):
    ctx.principal.require("ccb.vote")
    review, t = await _review_and_ticket(ctx, review_id)
    return {**review, "ticket": {"id": t.id, "key": t.key, "title": t.title, "status": t.status.value,
                                 "risk": t.arch_risk_score, "breaking": t.is_breaking_change},
            "votes": await ccb.votes_of(ctx.db, review_id),
            "freeze_conflict": await ccb.freeze_conflict(ctx.db, review["scheduled_deploy_at"],
                                                         review["window_duration"],
                                                         review["target_environment_id"])}


@router.get("/tickets/{ref}/reviews", summary="All CCB reviews of an item (history)")
async def ticket_reviews(ctx: Ctx, ref: str):
    t = await tickets.resolve(ctx, ref)
    ctx.principal.require("ticket.read_internal", org_id=t.organization_id, project_id=t.project_id, hide=True)
    rows = (await ctx.db.execute(text("""SELECT id, status::text AS status, threshold::text AS threshold,
                                          required_voters, is_emergency, opened_at, decided_at, conditions
                                          FROM ccb_reviews WHERE ticket_id = :t ORDER BY opened_at"""),
                                 {"t": t.id})).mappings().all()
    return [dict(r) | {"votes": await ccb.votes_of(ctx.db, r["id"])} for r in rows]


@router.post("/reviews/{review_id}/votes", status_code=status.HTTP_201_CREATED)
async def vote(ctx: Ctx, review_id: UUID, body: VoteIn):
    review, t = await _review_and_ticket(ctx, review_id, lock=True)
    ctx.principal.require("ccb.vote", org_id=t.organization_id, project_id=t.project_id)
    return await ccb.cast_vote(ctx.db, review=review, ticket=t, voter_id=ctx.principal.user_id,
                               voter_role=_voter_role(ctx, t), decision=body.decision,
                               comment=clean_text(body.comment), conditions=clean_text(body.conditions),
                               ip=ctx.ip, actor_kind=ctx.principal.kind)


@router.post("/reviews/{review_id}/emergency", summary="CCB-05: dual sign-off fast track")
async def emergency(ctx: Ctx, review_id: UUID, body: EmergencyIn):
    p = ctx.principal
    p.require("ccb.emergency_signoff")
    review, t = await _review_and_ticket(ctx, review_id, lock=True, scoped=False)
    roles = p.roles_for(org_id=t.organization_id, project_id=t.project_id)
    existing = {v["voter_role"] for v in await ccb.votes_of(ctx.db, review_id) if v["emergency"]}
    # Sign with a role not yet used (a person holding both roles still counts once).
    candidates = [r for r in ccb.EMERGENCY_ROLES if r in roles and f"emergency:{r}" not in existing] or \
                 [r for r in ccb.EMERGENCY_ROLES if r in roles]
    return await ccb.emergency_signoff(ctx.db, review=review, ticket=t, signer_id=p.user_id,
                                       signer_role=candidates[0] if candidates else "", ip=ctx.ip,
                                       justification=clean_text(body.justification))


@router.patch("/reviews/{review_id}")
async def patch_review(ctx: Ctx, review_id: UUID, body: ReviewPatch):
    ctx.principal.require("ccb.manage")
    review, t = await _review_and_ticket(ctx, review_id, lock=True)
    if review["status"] != "open":
        raise Conflict("Only open reviews can be changed")
    changes = body.model_dump(exclude_unset=True)
    if {"threshold", "required_voters"} & changes.keys() and await ccb.votes_of(ctx.db, review_id):
        raise Conflict("Threshold and quorum cannot change after voting has started")
    # Column fragments come from a fixed whitelist keyed by validated field names; values are bound.
    fragments = {"threshold": "threshold = CAST(:threshold AS ccb_threshold)",
                 "required_voters": "required_voters = :required_voters",
                 "scheduled_deploy_at": "scheduled_deploy_at = :scheduled_deploy_at",
                 "target_environment_id": "target_environment_id = :target_environment_id"}
    sets = ", ".join(fragments[k] for k in changes)
    if sets:
        await ctx.db.execute(text("UPDATE ccb_reviews SET " + sets + " WHERE id = :id"),  # noqa: S608 — whitelist
                             {**changes, "id": review_id})
        await audit(ctx.db, actor_id=ctx.principal.user_id, actor_kind="staff", action="ccb.review_update",
                    entity_type="ccb_review", entity_id=review_id, organization_id=t.organization_id,
                    after={k: str(v) for k, v in changes.items()}, ip=ctx.ip)
    return await get_review(ctx, review_id)


@router.post("/freeze-windows", status_code=status.HTTP_201_CREATED)
async def create_freeze(ctx: Ctx, body: FreezeIn):
    ctx.principal.require("ccb.manage")
    fid = (await ctx.db.execute(text("""
        INSERT INTO freeze_windows (environment_id, name, reason, starts_at, ends_at, created_by)
        VALUES (:env, :n, :r, :s, :e, :by) RETURNING id"""),
        {"env": body.environment_id, "n": clean_text(body.name), "r": clean_text(body.reason), "s": body.starts_at,
         "e": body.ends_at, "by": ctx.principal.user_id})).scalar_one()
    await audit(ctx.db, actor_id=ctx.principal.user_id, actor_kind="staff", action="ccb.freeze_create",
                entity_type="freeze_window", entity_id=fid, organization_id=None,
                after=body.model_dump(mode="json"), ip=ctx.ip)
    return {"id": fid, **body.model_dump(mode="json")}


@router.get("/freeze-windows")
async def list_freezes(ctx: Ctx, include_past: bool = False):
    if not (ctx.principal.has("ccb.vote") or ctx.principal.has("ccb.manage")):
        ctx.principal.require("ccb.vote")
    sql = "SELECT id, environment_id, name, reason, starts_at, ends_at FROM freeze_windows"
    if not include_past:
        sql += " WHERE ends_at > now()"
    return [dict(r) for r in (await ctx.db.execute(text(sql + " ORDER BY starts_at"))).mappings()]


@router.delete("/freeze-windows/{fid}", status_code=204, response_model=None)
async def delete_freeze(ctx: Ctx, fid: UUID) -> None:
    ctx.principal.require("ccb.manage")
    res = await ctx.db.execute(text("DELETE FROM freeze_windows WHERE id = :id RETURNING name"), {"id": fid})
    name = res.scalar_one_or_none()
    if name is None:
        raise NotFound()
    await audit(ctx.db, actor_id=ctx.principal.user_id, actor_kind="staff", action="ccb.freeze_delete",
                entity_type="freeze_window", entity_id=fid, organization_id=None, before={"name": name}, ip=ctx.ip)

