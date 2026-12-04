"""In-app notifications (own only) and outbound webhook subscriptions (admin)."""

from __future__ import annotations

import asyncio
import secrets
from typing import Literal
from urllib.parse import urlsplit
from uuid import UUID

from fastapi import APIRouter, Query, status
from pydantic import BaseModel, ConfigDict, Field, HttpUrl, field_validator
from sqlalchemy import text

from app.core.audit import audit
from app.core.errors import NotFound, Unprocessable
from app.core.principal import Ctx
from app.core.security import encrypt_secret

router = APIRouter(prefix="/api/v1", tags=["notifications"])

KNOWN_EVENTS = {"ticket.created", "ticket.transitioned", "comment.created", "note.created",
                "attachment.created", "sla.threshold"}


@router.get("/notifications")
async def my_notifications(ctx: Ctx, unread_only: bool = False, limit: int = Query(default=30, ge=1, le=100)):
    sql = """SELECT id, subject, body, created_at, read_at FROM notifications
              WHERE user_id = :u AND channel = 'in_app'"""
    if unread_only:
        sql += " AND read_at IS NULL"
    rows = (await ctx.db.execute(text(sql + " ORDER BY created_at DESC LIMIT :n"),
                                 {"u": ctx.principal.user_id, "n": limit})).mappings()
    return [dict(r) for r in rows]


@router.post("/notifications/{nid}/read", status_code=204, response_model=None)
async def mark_read(ctx: Ctx, nid: UUID) -> None:
    res = await ctx.db.execute(text("""UPDATE notifications SET read_at = COALESCE(read_at, now())
                                        WHERE id = :id AND user_id = :u RETURNING id"""),
                               {"id": nid, "u": ctx.principal.user_id})
    if res.first() is None:
        raise NotFound()


class WebhookIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    url: HttpUrl
    events: list[str] = Field(min_length=1, max_length=20)
    organization_id: UUID | None = None   # None = platform-level (internal consumers)
    format: Literal["cslms", "slack", "teams"] = "cslms"
    name: str = Field(default="", max_length=100)
    project_id: UUID | None = None        # only events of this project

    @field_validator("url")
    @classmethod
    def _https(cls, v: HttpUrl) -> HttpUrl:
        if v.scheme != "https":
            raise ValueError("webhook URL must use https")
        return v

    @field_validator("events")
    @classmethod
    def _known(cls, v: list[str]) -> list[str]:
        unknown = set(v) - KNOWN_EVENTS
        if unknown:
            raise ValueError(f"unknown events: {sorted(unknown)}")
        return sorted(set(v))


@router.post("/webhooks", status_code=status.HTTP_201_CREATED)
async def create_webhook(ctx: Ctx, body: WebhookIn):
    ctx.principal.require("admin.config")
    if body.organization_id:
        from app.modules.notifications.dispatcher import CUSTOMER_SAFE_EVENTS
        if set(body.events) - CUSTOMER_SAFE_EVENTS:
            raise Unprocessable(f"Customer-scoped webhooks may only use: {sorted(CUSTOMER_SAFE_EVENTS)}")
    chat = body.format in ("slack", "teams")
    if chat:
        from app.modules.notifications.delivery import UnsafeTarget, check_chat_target
        try:
            check_chat_target(body.format, str(body.url))
        except UnsafeTarget as e:
            raise Unprocessable(str(e)) from None
        parts = urlsplit(str(body.url))
        shown = f"https://{parts.hostname}/…"        # the full URL is a credential: never shown, even in part
        secret, stored = str(body.url), encrypt_secret(str(body.url))
    else:
        secret = "whsec_" + secrets.token_urlsafe(32)
        shown, stored = str(body.url), encrypt_secret(secret)
    wid = (await ctx.db.execute(text("""
        INSERT INTO webhook_subscriptions (organization_id, url, secret, events, created_by, format, name, project_id)
        VALUES (:o, :u, :s, :e, :by, :f, :n, :p) RETURNING id"""),
        {"o": body.organization_id, "u": shown, "s": stored, "e": body.events, "by": ctx.principal.user_id,
         "f": body.format, "n": body.name.strip(), "p": body.project_id})).scalar_one()
    await audit(ctx.db, actor_id=ctx.principal.user_id, actor_kind="staff", action="webhook.create",
                entity_type="webhook_subscription", entity_id=wid, organization_id=body.organization_id,
                after={"url": shown, "events": body.events, "format": body.format,
                       "project_id": str(body.project_id) if body.project_id else None}, ip=ctx.ip)
    out = {"id": wid, "url": shown, "events": body.events, "format": body.format}
    if not chat:
        out["signing_secret"] = secret      # shown exactly once
    return out


@router.get("/webhooks")
async def list_webhooks(ctx: Ctx):
    ctx.principal.require("admin.config")
    rows = (await ctx.db.execute(text("""SELECT id, organization_id, url, events, is_active, created_at, format, name,
                                                 project_id FROM webhook_subscriptions ORDER BY created_at"""))).mappings()
    return [dict(r) for r in rows]


@router.delete("/webhooks/{wid}", status_code=204, response_model=None)
async def disable_webhook(ctx: Ctx, wid: UUID) -> None:
    ctx.principal.require("admin.config")
    res = await ctx.db.execute(text("UPDATE webhook_subscriptions SET is_active = false WHERE id = :id RETURNING id"),
                               {"id": wid})
    if res.first() is None:
        raise NotFound()
    await audit(ctx.db, actor_id=ctx.principal.user_id, actor_kind="staff", action="webhook.disable",
                entity_type="webhook_subscription", entity_id=wid, organization_id=None, ip=ctx.ip)


@router.post("/webhooks/{wid}/test", summary="Send a test message to a Slack / Teams channel")
async def test_webhook(ctx: Ctx, wid: UUID):
    ctx.principal.require("admin.config")
    import httpx

    from app.core.security import decrypt_secret
    from app.modules.notifications.delivery import UnsafeTarget, chat_payload, check_chat_target
    row = (await ctx.db.execute(text("SELECT format, secret FROM webhook_subscriptions WHERE id = :id AND is_active"),
                                {"id": wid})).mappings().first()
    if row is None:
        raise NotFound()
    if row["format"] not in ("slack", "teams"):
        raise Unprocessable("Test messages are available for Slack and Teams channels")
    url = decrypt_secret(row["secret"]) or ""
    try:
        await asyncio.to_thread(check_chat_target, row["format"], url)
        async with httpx.AsyncClient(timeout=5.0, follow_redirects=False) as c:
            r = await c.post(url, json=chat_payload(row["format"], {
                "title": "CSLMS test message", "text": "This channel will receive CSLMS notifications.", "url": ""}))
        ok = 200 <= r.status_code < 300
        return {"ok": ok, "status": r.status_code}
    except (UnsafeTarget, httpx.HTTPError) as e:
        return {"ok": False, "status": None, "problem": str(e) or type(e).__name__}


@router.get("/auth/me/notification-preferences", summary="My e-mail preferences per notification category")
async def get_prefs(ctx: Ctx):
    from app.modules.notifications.dispatcher import PREF_CATEGORIES
    prefs = (await ctx.db.execute(text("SELECT notification_prefs FROM users WHERE id = :u"),
                                  {"u": ctx.principal.user_id})).scalar_one() or {}
    if isinstance(prefs, str):
        import json
        prefs = json.loads(prefs)
    return [{"category": k, "label": v, "email": prefs.get(k, True) is not False} for k, v in PREF_CATEGORIES.items()]


@router.put("/auth/me/notification-preferences", summary="Switch e-mail on or off per category (in-app always stays on)")
async def put_prefs(ctx: Ctx, body: dict[str, bool]):
    from app.modules.notifications.dispatcher import PREF_CATEGORIES
    unknown = set(body) - set(PREF_CATEGORIES)
    if unknown:
        raise Unprocessable(f"Unknown categories: {sorted(unknown)}")
    import json
    await ctx.db.execute(text("UPDATE users SET notification_prefs = notification_prefs || CAST(:p AS jsonb) WHERE id = :u"),
                         {"p": json.dumps({k: bool(v) for k, v in body.items()}), "u": ctx.principal.user_id})
    return await get_prefs(ctx)
