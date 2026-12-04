"""Phase 9.2 — canned responses: reusable staff replies with placeholders, rendered on the server.

Placeholders: {{customer_name}} (the requester), {{ticket_key}}, {{ticket_title}}, {{agent_name}},
{{portal_link}}. Unknown placeholders are left as typed so mistakes stay visible before sending.
Managed by support staff (ticket.triage) and engineering leads (dev.manage); usable by all staff.
"""

from __future__ import annotations

import re
import uuid
from typing import Literal

from fastapi import APIRouter, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text

from app.core.audit import audit
from app.core.config import get_settings
from app.core.db import elevated
from app.core.errors import Forbidden, NotFound
from app.core.principal import Ctx
from app.core.sanitize import clean_text
from app.modules.tickets import service as tickets

router = APIRouter(prefix="/api/v1", tags=["service desk"])
PLACEHOLDER = re.compile(r"\{\{\s*([a-z_]+)\s*\}\}")


class CannedIn(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    title: str = Field(min_length=2, max_length=120)
    body: str = Field(min_length=1, max_length=20000)
    audience: Literal["public", "internal"] = "public"
    project_id: uuid.UUID | None = None
    is_active: bool = True


def _staff(ctx: Ctx) -> None:
    if not ctx.principal.is_staff:
        raise NotFound()


def _manager(ctx: Ctx) -> None:
    _staff(ctx)
    p = ctx.principal
    if not (p.has("ticket.triage") or p.has("dev.manage") or p.has("admin.config")):
        raise Forbidden("Managing canned responses requires a support or engineering-lead role")


@router.get("/canned-responses", summary="Reply templates (global ones plus those of a project)")
async def list_canned(ctx: Ctx, project_id: uuid.UUID | None = None, include_inactive: bool = Query(default=False)):
    _staff(ctx)
    rows = (await ctx.db.execute(text("""
        SELECT c.id, c.project_id, p.key AS project_key, c.title, c.body, c.audience, c.is_active, c.updated_at
          FROM canned_responses c LEFT JOIN projects p ON p.id = c.project_id
         WHERE (c.project_id IS NULL OR CAST(:p AS uuid) IS NULL OR c.project_id = :p)
           AND (:all OR c.is_active)
         ORDER BY c.project_id NULLS FIRST, c.title"""), {"p": project_id, "all": include_inactive})).mappings()
    return [dict(r) for r in rows]


@router.post("/canned-responses", status_code=201)
async def create_canned(ctx: Ctx, body: CannedIn):
    _manager(ctx)
    cid = uuid.uuid4()
    await ctx.db.execute(text("""INSERT INTO canned_responses (id, project_id, title, body, audience, is_active, created_by)
                                 VALUES (:i, :p, :t, :b, :a, :act, :by)"""),
                         {"i": cid, "p": body.project_id, "t": clean_text(body.title), "b": clean_text(body.body),
                          "a": body.audience, "act": body.is_active, "by": ctx.principal.user_id})
    await audit(ctx.db, actor_id=ctx.principal.user_id, actor_kind="staff", action="canned.create",
                entity_type="canned_response", entity_id=cid, organization_id=None,
                after={"title": body.title, "audience": body.audience}, ip=ctx.ip)
    return {"id": cid}


@router.put("/canned-responses/{cid}")
async def update_canned(ctx: Ctx, cid: uuid.UUID, body: CannedIn):
    _manager(ctx)
    res = await ctx.db.execute(text("""UPDATE canned_responses SET project_id = :p, title = :t, body = :b, audience = :a,
                                       is_active = :act, updated_at = now() WHERE id = :i RETURNING id"""),
                               {"i": cid, "p": body.project_id, "t": clean_text(body.title), "b": clean_text(body.body),
                                "a": body.audience, "act": body.is_active})
    if res.first() is None:
        raise NotFound()
    await audit(ctx.db, actor_id=ctx.principal.user_id, actor_kind="staff", action="canned.update",
                entity_type="canned_response", entity_id=cid, organization_id=None,
                after={"title": body.title, "active": body.is_active}, ip=ctx.ip)
    return {"id": cid}


@router.post("/canned-responses/{cid}/render", summary="Fill the placeholders for one item")
async def render_canned(ctx: Ctx, cid: uuid.UUID, ticket: str = Query(max_length=40)):
    _staff(ctx)
    row = (await ctx.db.execute(text("SELECT body, audience FROM canned_responses WHERE id = :i AND is_active"),
                                {"i": cid})).mappings().first()
    if row is None:
        raise NotFound()
    t = await tickets.resolve(ctx, ticket)
    async with elevated(ctx.db):         # the requester's display name only
        reporter = (await ctx.db.execute(text("SELECT display_name FROM users WHERE id = :u"),
                                         {"u": t.reporter_id})).scalar_one_or_none() or "there"
    values = {"customer_name": reporter, "ticket_key": t.key, "ticket_title": t.title,
              "agent_name": ctx.principal.display_name,
              "portal_link": get_settings().portal_base_url.rstrip("/") + f"/portal/tickets/{t.key}"}
    body = PLACEHOLDER.sub(lambda m: values.get(m.group(1), m.group(0)), row["body"])
    return {"body": body, "audience": row["audience"]}
