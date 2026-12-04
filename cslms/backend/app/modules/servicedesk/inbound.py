"""Phase 9.5 — e-mail-to-ticket.

The mail provider (SendGrid Inbound Parse, Mailgun routes, Postmark inbound) or the bundled relay script
(deploy/scripts/mail-relay.py: IMAP mailbox or MTA pipe) POSTs a normalised JSON message, HMAC-signed with
CSLMS_INBOUND_MAIL_SECRET (header ``X-CSLMS-Signature: t=<unix>,v1=<hex>``, 5-minute tolerance).

Rules (each rejection is logged in inbound_mails and audited; nothing is auto-replied, to avoid
backscatter and account enumeration):
* sender authenticated by the provider (DKIM or SPF pass) unless explicitly disabled;
* the From address must be an active customer user; their organisation must be active;
* a subject containing an item key the sender may see -> public reply on that request;
  otherwise a new request in the project from ``support+KEY@…`` or the default project, which the
  organisation must subscribe to;
* quoted history is stripped; Message-ID is processed once (idempotent); attachments go through the
  same checks as portal uploads; everything runs as the sender, under RLS.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import re
import time
import uuid
from typing import Any

from fastapi import APIRouter, Query, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select, text

from app.core.audit import audit
from app.core.config import get_settings
from app.core.db import SYSTEM_CONTEXT, bind_context, get_sessionmaker
from app.core.errors import Forbidden, NotFound, Unauthorized, Unprocessable
from app.core.principal import Ctx, RequestContext, load_principal
from app.models import Project
from app.modules.tickets import schemas as sc
from app.modules.tickets import service as tickets

router = APIRouter(prefix="/api/v1/integrations/mail", tags=["service desk"])
KEY_IN_SUBJECT = re.compile(r"\b([A-Z][A-Z0-9]{1,9}-\d{1,9})\b")
PLUS_TAG = re.compile(r"^[^+@]+\+([A-Za-z][A-Za-z0-9]{1,9})@", re.IGNORECASE)
QUOTE_START = re.compile(r"^(On .{5,200} wrote:|-----Original Message-----|From: .+|_{5,})\s*$", re.IGNORECASE)
TOLERANCE = 300


class MailAttachment(BaseModel):
    model_config = ConfigDict(extra="ignore")
    filename: str = Field(max_length=255)
    content_b64: str = Field(max_length=40_000_000)


class InboundMail(BaseModel):
    model_config = ConfigDict(extra="ignore")
    message_id: str = Field(min_length=3, max_length=500)
    from_address: str = Field(alias="from", min_length=3, max_length=320)
    to: str = Field(default="", max_length=320)
    subject: str = Field(default="", max_length=500)
    text: str = Field(default="", max_length=200_000)
    dkim: str | None = Field(default=None, max_length=20)          # provider verdicts: pass | fail | none
    spf: str | None = Field(default=None, max_length=20)
    attachments: list[MailAttachment] = Field(default_factory=list, max_length=10)


def verify_signature(secret: str, header: str, body: bytes, now: float | None = None) -> bool:
    parts = dict(p.split("=", 1) for p in header.split(",") if "=" in p)
    try:
        ts = int(parts.get("t", ""))
    except ValueError:
        return False
    if abs((now or time.time()) - ts) > TOLERANCE:
        return False
    mac = hmac.new(secret.encode(), f"{ts}.".encode() + body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(mac, parts.get("v1", ""))


def strip_quoted(body: str) -> str:
    out = []
    for line in body.replace("\r\n", "\n").split("\n"):
        if QUOTE_START.match(line.strip()):
            break
        if line.lstrip().startswith(">"):
            continue
        out.append(line)
    return "\n".join(out).strip()


def _address(raw: str) -> str:
    m = re.search(r"<([^>]+)>", raw)
    return (m.group(1) if m else raw).strip().lower()


@router.post("/inbound", summary="Inbound e-mail (signed by the mail provider or relay)")
async def inbound(request: Request):
    s = get_settings()
    secret = s.inbound_mail_secret.get_secret_value()
    if not secret:
        raise NotFound()                                   # feature disabled
    raw = await request.body()
    if len(raw) > 45_000_000 or not verify_signature(secret, request.headers.get("x-cslms-signature", ""), raw):
        raise Unauthorized("Invalid signature")
    try:
        mail = InboundMail.model_validate_json(raw)
    except ValueError:
        raise Unprocessable("Malformed message") from None
    sender = _address(mail.from_address)
    ip = request.client.host if request.client else None

    async with get_sessionmaker()() as db:
        async with db.begin():
            await bind_context(db, SYSTEM_CONTEXT)
            if (await db.execute(text("SELECT 1 FROM inbound_mails WHERE message_id = :m"), {"m": mail.message_id})).first():
                return {"outcome": "duplicate"}
            user = (await db.execute(text("""SELECT u.id, u.status::text AS status, u.kind::text AS kind, o.is_active
                FROM users u JOIN organizations o ON o.id = u.organization_id WHERE lower(u.email) = :e"""),
                {"e": sender})).mappings().first()
            reason = None
            if s.inbound_require_sender_auth and "pass" not in ((mail.dkim or "").lower(), (mail.spf or "").lower()):
                reason = "sender not authenticated (no DKIM/SPF pass)"
            elif user is None or user["kind"] != "customer":
                reason = "unknown sender"
            elif user["status"] != "active" or not user["is_active"]:
                reason = "sender not active"
            if reason:
                return await _log(db, mail, sender, "rejected", reason, None, None, ip)
            principal = await load_principal(db, user["id"])
        # Act as the sender, in their own transaction, under RLS.
        async with db.begin():
            await bind_context(db, principal.db_context())
            ctx = RequestContext(principal=principal, db=db, ip=ip)
            body = strip_quoted(mail.text) or "(no text)"
            target = None
            for key in KEY_IN_SUBJECT.findall(mail.subject.upper()):
                try:
                    target = await tickets.resolve(ctx, key)
                    break
                except NotFound:
                    continue
            try:
                async with db.begin_nested():               # all-or-nothing for the message itself
                    if target is not None:
                        await tickets.add_comment(ctx, target.key, sc.CommentCreateCustomer(content=body[:50_000]))
                        outcome, t = "replied", target
                    else:
                        project = await _project(db, mail.to, s.inbound_default_project)
                        t = await tickets.create(ctx, enforce_required_fields=False, body=sc.TicketCreateCustomer(
                            project_id=project.id, type="request", title=(mail.subject.strip() or "E-mail request")[:255],
                            description=body[:50_000]))
                        outcome = "created"
                stored = await _attachments(ctx, t, mail.attachments)
            except (NotFound, Unprocessable) as e:
                reason = e.detail if isinstance(e, Unprocessable) else "no project for this address"
                failed = True
            else:
                failed = False
        if failed:
            async with db.begin():
                await bind_context(db, SYSTEM_CONTEXT)
                return await _log(db, mail, sender, "rejected", reason, user["id"], None, ip)
        async with db.begin():
            await bind_context(db, SYSTEM_CONTEXT)
            out = await _log(db, mail, sender, outcome, None, user["id"], t.id, ip)
        return {**out, "key": t.key, "attachments": stored}


async def _project(db, to: str, default_key: str) -> Project:
    m = PLUS_TAG.match(_address(to))
    key = (m.group(1) if m else default_key).upper()
    if not key:
        raise NotFound()
    p = (await db.execute(select(Project).where(Project.key == key, Project.is_active.is_(True)))).scalar_one_or_none()
    if p is None:
        raise NotFound()
    return p


async def _attachments(ctx: RequestContext, t: Any, items: list[MailAttachment]) -> int:
    from app.modules.attachments.router import store_attachment
    n = 0
    for a in items:
        try:
            data = base64.b64decode(a.content_b64, validate=True)
            await store_attachment(ctx, t, a.filename, data, False)
            n += 1
        except (binascii.Error, ValueError, Unprocessable):
            continue                                       # skipped; the message itself still counts
    return n


async def _log(db, mail: InboundMail, sender: str, outcome: str, reason: str | None, user_id, ticket_id, ip) -> dict:
    mid = uuid.uuid4()
    await db.execute(text("""INSERT INTO inbound_mails (id, message_id, from_address, to_address, subject, outcome, reason,
        user_id, ticket_id) VALUES (:i, :m, :f, :to, :s, :o, :r, :u, :t)"""),
        {"i": mid, "m": mail.message_id, "f": sender[:320], "to": mail.to[:320], "s": mail.subject[:500], "o": outcome,
         "r": reason, "u": user_id, "t": ticket_id})
    await audit(db, actor_id=user_id, actor_kind="system", action=f"mail.{outcome}", entity_type="inbound_mail",
                entity_id=mid, organization_id=None, after={"from": sender, "reason": reason}, ip=ip)
    return {"outcome": outcome, "reason": reason}


@router.get("/log", summary="Recent inbound e-mails and their outcome (support managers, administrators)")
async def mail_log(ctx: Ctx, limit: int = Query(default=100, ge=1, le=500)):
    p = ctx.principal
    if not p.is_staff:
        raise NotFound()
    if not (p.has("admin.config") or p.has("sla.manage")):
        raise Forbidden("Requires administration or support-manager rights")
    rows = (await ctx.db.execute(text("""SELECT m.received_at, m.from_address, m.to_address, m.subject, m.outcome, m.reason,
        t.key FROM inbound_mails m LEFT JOIN tickets t ON t.id = m.ticket_id ORDER BY m.received_at DESC LIMIT :n"""),
        {"n": limit})).mappings()
    return {"enabled": bool(get_settings().inbound_mail_secret.get_secret_value()), "messages": [dict(r) for r in rows]}
