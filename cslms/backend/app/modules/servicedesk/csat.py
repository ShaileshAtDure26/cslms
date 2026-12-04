"""Phase 9.3 — customer satisfaction (CSAT).

The requester rates a released or closed request 1-5 (+ optional comment), once, and may change the
rating for 14 days. A rating of 1 or 2 alerts support managers. Staff see the rating on the item.
"""

from __future__ import annotations

import datetime as dt

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text

from app.core.audit import audit, emit
from app.core.errors import Forbidden, Unprocessable
from app.core.principal import Ctx, utcnow
from app.core.sanitize import clean_text
from app.models import Status
from app.modules.tickets import service as tickets

router = APIRouter(prefix="/api/v1", tags=["service desk"])
RATABLE = (Status.released, Status.closed)
CHANGE_WINDOW = dt.timedelta(days=14)


class RatingIn(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    rating: int = Field(ge=1, le=5)
    comment: str = Field(default="", max_length=2000)


@router.get("/tickets/{ref}/satisfaction", summary="The requester's rating of a request")
async def get_rating(ctx: Ctx, ref: str):
    t = await tickets.resolve(ctx, ref)
    row = (await ctx.db.execute(text("SELECT rating, comment, created_at, updated_at FROM csat_responses "
                                     "WHERE ticket_id = :t"), {"t": t.id})).mappings().first()
    can_rate = (ctx.principal.is_customer and ctx.principal.user_id == t.reporter_id and t.status in RATABLE
                and (row is None or utcnow() - row["created_at"] < CHANGE_WINDOW))
    return {"rating": dict(row) if row else None, "can_rate": can_rate}


@router.put("/tickets/{ref}/satisfaction", summary="Rate a released or closed request (requester only)")
async def rate(ctx: Ctx, ref: str, body: RatingIn):
    p = ctx.principal
    t = await tickets.resolve(ctx, ref)
    if not p.is_customer or p.user_id != t.reporter_id:
        raise Forbidden("Only the person who raised the request can rate it")
    if t.status not in RATABLE:
        raise Unprocessable("Requests can be rated once they are released or closed")
    prev = (await ctx.db.execute(text("SELECT rating, created_at FROM csat_responses WHERE ticket_id = :t"),
                                 {"t": t.id})).mappings().first()
    if prev and utcnow() - prev["created_at"] >= CHANGE_WINDOW:
        raise Unprocessable("Ratings can be changed for 14 days")
    await ctx.db.execute(text("""INSERT INTO csat_responses (ticket_id, organization_id, user_id, rating, comment)
        VALUES (:t, :o, :u, :r, :c)
        ON CONFLICT (ticket_id) DO UPDATE SET rating = :r, comment = :c, updated_at = now()"""),
        {"t": t.id, "o": t.organization_id, "u": p.user_id, "r": body.rating, "c": clean_text(body.comment)})
    await audit(ctx.db, actor_id=p.user_id, actor_kind="customer", action="csat.rate", entity_type="ticket",
                entity_id=t.id, organization_id=t.organization_id, after={"rating": body.rating}, ip=ctx.ip)
    if body.rating <= 2 and (prev is None or prev["rating"] > 2):
        await emit(ctx.db, event_type="csat.low", aggregate_type="ticket", aggregate_id=t.id,
                   organization_id=t.organization_id, payload={"rating": body.rating})
    return await get_rating(ctx, ref)
