"""Outbox → notifications / webhooks (NOT-01, NOT-02).

Safety rules
------------
* Events carry IDs only. Content is re-read here and rendered PER AUDIENCE:
  customers get the customer-safe stage and key/title, never internal notes,
  assignee identity, severity, risk or SCM data.
* Every recipient is re-checked at send time (``eligible``): customers must
  belong to the ticket's org and the event must be public; staff must hold
  ``ticket.read`` in a scope covering the ticket.
* Idempotent: notifications UNIQUE (event, user, channel); webhook deliveries
  UNIQUE (subscription, event). Re-processing an event never duplicates.
* Runs entirely in SYSTEM context (the worker).
"""

from __future__ import annotations

import datetime as dt
import json
import logging
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.rbac import ROLES
from app.models import Status
from app.modules.workflow.fsm import CUSTOMER_STAGE

log = logging.getLogger("cslms.notify")
MAX_ATTEMPTS = 8

# Events a CUSTOMER-org webhook subscription may ever receive.
CUSTOMER_SAFE_EVENTS = frozenset({"ticket.created", "ticket.transitioned", "comment.created"})


@dataclass
class TicketInfo:
    id: UUID
    key: str
    title: str
    status: Status
    organization_id: UUID
    project_id: UUID
    reporter_id: UUID
    assignee_id: UUID | None


@dataclass
class Message:
    user_id: UUID
    subject: str
    body: str
    channels: tuple[str, ...] = ("in_app", "email")


def _one_line(s: str, n: int = 120) -> str:
    """Header-safe: no CR/LF (mail header injection), bounded length."""
    s = " ".join(s.split())
    return s if len(s) <= n else s[: n - 1] + "…"


async def _ticket(db: AsyncSession, tid: UUID) -> TicketInfo | None:
    r = (await db.execute(text("""SELECT id, key, title, status::text AS status, organization_id, project_id,
                                         reporter_id, assignee_id FROM tickets WHERE id = :t"""),
                          {"t": tid})).mappings().first()
    if r is None:
        return None
    d = dict(r)
    d["status"] = Status(d["status"])
    return TicketInfo(**d)


async def eligible(db: AsyncSession, user_id: UUID, t: TicketInfo, *, internal: bool) -> str | None:
    """Return the recipient's audience ('customer'|'staff') or None if they may not receive it."""
    u = (await db.execute(text("SELECT kind::text AS kind, status::text AS status, organization_id FROM users "
                               "WHERE id = :u"), {"u": user_id})).mappings().first()
    if u is None or u["status"] != "active":
        return None
    grants = (await db.execute(text("""
        SELECT role_code, scope_type::text AS st, scope_id FROM user_roles
         WHERE user_id = :u AND valid_from <= now() AND (valid_to IS NULL OR valid_to > now())"""),
        {"u": user_id})).mappings().all()
    if u["kind"] == "customer":
        if internal or u["organization_id"] != t.organization_id:
            return None
        roles = {g["role_code"] for g in grants if g["st"] == "organization" and g["scope_id"] == t.organization_id}
        if user_id == t.reporter_id or "customer_manager" in roles:
            return "customer"
        watcher = (await db.execute(text("SELECT 1 FROM ticket_watchers WHERE ticket_id = :t AND user_id = :u"),
                                    {"t": t.id, "u": user_id})).first()
        return "customer" if watcher and roles else None
    for g in grants:
        rd = ROLES.get(g["role_code"])
        if rd is None or rd.principal_kind != "staff" or "ticket.read" not in rd.permissions:
            continue
        if internal and "ticket.read_internal" not in rd.permissions:
            continue
        if g["st"] == "global" or (g["st"] == "organization" and g["scope_id"] == t.organization_id) or \
                (g["st"] == "project" and g["scope_id"] == t.project_id):
            return "staff"
    return None


def _links(t: TicketInfo) -> tuple[str, str]:
    base = get_settings().portal_base_url.rstrip("/")
    return f"{base}/portal/tickets/{t.key}", f"{base}/workspace/tickets/{t.key}"


def _customer_msg(uid: UUID, t: TicketInfo, headline: str) -> Message:
    portal, _ = _links(t)
    return Message(uid, _one_line(f"[{t.key}] {headline}"),
                   f"{headline}\n\nRequest: {t.key} — {t.title}\nCurrent stage: {CUSTOMER_STAGE[t.status]}\n\n"
                   f"View it in the customer portal: {portal}\n")


def _staff_msg(uid: UUID, t: TicketInfo, headline: str, detail: str = "") -> Message:
    _, ws = _links(t)
    return Message(uid, _one_line(f"[{t.key}] {headline}"),
                   f"{headline}\n\n{t.key} — {t.title}\nStatus: {t.status.value}\n{detail}\n{ws}\n")


async def _customer_audience(db: AsyncSession, t: TicketInfo) -> list[UUID]:
    rows = (await db.execute(text("""
        SELECT :rep AS u UNION SELECT w.user_id FROM ticket_watchers w WHERE w.ticket_id = :t"""),
        {"rep": t.reporter_id, "t": t.id})).scalars().all()
    return list(dict.fromkeys(rows))


async def _staff_watchers(db: AsyncSession, t: TicketInfo) -> list[UUID]:
    return list((await db.execute(text("""
        SELECT w.user_id FROM ticket_watchers w JOIN users u ON u.id = w.user_id
         WHERE w.ticket_id = :t AND u.kind = 'staff' AND u.status = 'active'"""), {"t": t.id})).scalars())


async def _support_managers(db: AsyncSession, t: TicketInfo) -> list[UUID]:
    return list((await db.execute(text("""
        SELECT DISTINCT ur.user_id FROM user_roles ur JOIN users u ON u.id = ur.user_id
         WHERE ur.role_code = 'support_manager' AND u.status = 'active'
           AND (ur.scope_type = 'global' OR (ur.scope_type = 'organization' AND ur.scope_id = :o)
                OR (ur.scope_type = 'project' AND ur.scope_id = :p))"""),
        {"o": t.organization_id, "p": t.project_id})).scalars())


async def build_messages(db: AsyncSession, ev: dict[str, Any]) -> list[tuple[Message, bool]]:
    """Returns (message, internal) pairs. ``internal`` drives the eligibility check."""
    etype, payload = ev["event_type"], ev["payload"] or {}
    if ev["aggregate_type"] != "ticket":
        return []
    t = await _ticket(db, ev["aggregate_id"])
    if t is None:
        return []
    out: list[tuple[Message, bool]] = []

    if etype == "ticket.created":
        reporter_kind = (await db.execute(text("SELECT kind::text FROM users WHERE id = :u"),
                                          {"u": t.reporter_id})).scalar_one_or_none()
        if reporter_kind == "customer":       # staff creating internal work get no "we received" mail
            out.append((_customer_msg(t.reporter_id, t, "We received your request"), False))

    elif etype in ("comment.created", "note.created"):
        internal = etype == "note.created"
        c = (await db.execute(text("SELECT author_id, is_internal FROM ticket_comments WHERE id = :c"),
                              {"c": UUID(payload["comment_id"])})).mappings().first()
        if c is None or c["is_internal"] != internal:
            return []
        author_kind = (await db.execute(text("SELECT kind::text FROM users WHERE id = :u"),
                                        {"u": c["author_id"]})).scalar_one()
        if not internal and author_kind == "staff":
            for uid in await _customer_audience(db, t):
                out.append((_customer_msg(uid, t, "New reply from Support"), False))
        label = "New internal note" if internal else "New public comment"
        for uid in dict.fromkeys(([t.assignee_id] if t.assignee_id else []) + await _staff_watchers(db, t)):
            out.append((_staff_msg(uid, t, label), internal))
        out = [(m, i) for m, i in out if m.user_id != c["author_id"]]

    elif etype == "mention.created":
        c = (await db.execute(text("""SELECT c.is_internal, c.content, u.display_name FROM ticket_comments c
                                          JOIN users u ON u.id = c.author_id WHERE c.id = :c"""),
                              {"c": UUID(payload["comment_id"])})).mappings().first()
        if c is None:
            return []
        excerpt = c["content"][:400] + ("…" if len(c["content"]) > 400 else "")
        for raw in payload.get("user_ids", []):
            out.append((_staff_msg(UUID(raw), t, f"{c['display_name']} mentioned you", "\n" + excerpt + "\n"),
                        bool(c["is_internal"])))

    elif etype == "ticket.transitioned":
        frm, to = Status(payload["from"]), Status(payload["to"])
        actor = (await db.execute(text("""SELECT actor_id FROM ticket_transitions WHERE ticket_id = :t
                                           ORDER BY created_at DESC LIMIT 1"""), {"t": t.id})).scalar_one_or_none()
        if CUSTOMER_STAGE[frm] != CUSTOMER_STAGE[to]:
            for uid in await _customer_audience(db, t):
                if uid != actor:
                    out.append((_customer_msg(uid, t, f"Your request is now: {CUSTOMER_STAGE[to]}"), False))
        if to in (Status.released, Status.closed) and frm not in (Status.released, Status.closed):
            portal, _ = _links(t)       # Phase 9.3: ask the requester how we did
            out.append((Message(t.reporter_id, _one_line(f"[{t.key}] How did we do?"),
                                f"Your request {t.key} — {t.title} is {CUSTOMER_STAGE[to].lower()}.\n\n"
                                f"Please rate our service (1–5, one click): {portal}#rate\n", ("email",)), False))
        for uid in dict.fromkeys(([t.assignee_id] if t.assignee_id else []) + await _staff_watchers(db, t)):
            if uid != actor:
                out.append((_staff_msg(uid, t, f"Status changed {frm.value} → {to.value}"), True))

    elif etype == "ccb.review_opened":
        approvers = (await db.execute(text("""
            SELECT DISTINCT ur.user_id FROM user_roles ur JOIN users u ON u.id = ur.user_id
             WHERE ur.role_code IN ('ccb_approver', 'engineering_director') AND u.status = 'active'
               AND (ur.scope_type = 'global' OR (ur.scope_type = 'organization' AND ur.scope_id = :o)
                    OR (ur.scope_type = 'project' AND ur.scope_id = :p))"""),
            {"o": t.organization_id, "p": t.project_id})).scalars().all()
        for uid in approvers:
            out.append((_staff_msg(uid, t, "CCB review requested", "A change awaits your vote in the CCB queue."),
                        True))

    elif etype in ("ccb.approved", "ccb.rejected"):
        # CCB-06: customer organization admins learn that their enhancement was approved.
        if etype == "ccb.approved":
            managers = (await db.execute(text("""
                SELECT ur.user_id FROM user_roles ur JOIN users u ON u.id = ur.user_id
                 WHERE ur.role_code = 'customer_manager' AND ur.scope_type = 'organization'
                   AND ur.scope_id = :o AND u.organization_id = :o AND u.status = 'active'"""),
                {"o": t.organization_id})).scalars().all()
            for uid in managers:
                out.append((_customer_msg(uid, t, "Your request was approved for implementation"), False))
        if t.assignee_id:
            out.append((_staff_msg(t.assignee_id, t, f"CCB decision: {payload.get('outcome')}"), True))

    elif etype == "csat.low":
        for uid in await _support_managers(db, t):
            out.append((_staff_msg(uid, t, f"Low satisfaction rating: {payload.get('rating')}/5",
                                   "Consider contacting the customer."), True))

    elif etype == "sla.threshold":
        th, clock = payload.get("threshold"), payload.get("clock", "")
        headline = (f"SLA BREACHED ({clock.replace('_', ' ')})" if th == 100
                    else f"SLA {th}% of {clock.replace('_', ' ')} target elapsed")
        if th == 50:
            headline += " — ticket is unassigned"
        recips = await _support_managers(db, t)
        if t.assignee_id:
            recips.append(t.assignee_id)
        for uid in dict.fromkeys(recips):
            out.append((_staff_msg(uid, t, headline), True))
    return out


async def _webhook_body(t: TicketInfo | None, ev: dict[str, Any], customer_sub: bool) -> dict[str, Any]:
    body: dict[str, Any] = {"event_id": str(ev["id"]), "event_type": ev["event_type"],
                            "occurred_at": ev["created_at"].isoformat()}
    if t:
        body["ticket"] = {"id": str(t.id), "key": t.key}
        if ev["event_type"] == "ticket.transitioned":
            body["ticket"]["stage" if customer_sub else "status"] = (
                CUSTOMER_STAGE[t.status] if customer_sub else t.status.value)
    return body


def chat_message(t: TicketInfo | None, ev: dict[str, Any], customer_sub: bool) -> dict[str, str]:
    """One-line chat message (Slack / Teams). Customer-scoped channels get customer-safe wording + portal links."""
    et, payload = ev["event_type"], ev.get("payload") or {}
    if et == "ticket.created":
        headline = "New request"
    elif et == "ticket.transitioned" and t is not None:
        frm, to = Status(payload["from"]), Status(payload["to"])
        headline = (f"Now: {CUSTOMER_STAGE[to]}" if customer_sub
                    else f"Status {frm.value.replace('_', ' ')} → {to.value.replace('_', ' ')}")
    elif et == "comment.created":
        headline = "New reply" if customer_sub else "New comment"
    elif et == "note.created":
        headline = "New internal note"
    elif et == "attachment.created":
        headline = "New attachment"
    elif et == "sla.threshold":
        th = payload.get("threshold")
        headline = "SLA breached" if th == 100 else f"SLA {th}% elapsed"
    else:
        headline = et
    if t is None:
        return {"title": headline, "text": headline, "url": ""}
    portal, ws = _links(t)
    return {"title": f"[{t.key}] {headline}", "text": t.title, "url": portal if customer_sub else ws}


async def _account_mail(db: AsyncSession, ev: dict[str, Any]) -> int:
    """Invitation / password-reset e-mail. The raw token is decrypted once, put in the
    e-mail body (redacted after delivery) and its encrypted copy is destroyed."""
    from app.core.security import decrypt_secret
    from app.core.settings_store import section
    tid = UUID((ev["payload"] or {})["token_id"])
    row = (await db.execute(text("""
        SELECT t.token_enc, t.purpose::text AS purpose, t.expires_at, u.id AS user_id, u.display_name,
               u.kind::text AS kind, u.organization_id, o.name AS org
          FROM user_tokens t JOIN users u ON u.id = t.user_id JOIN organizations o ON o.id = u.organization_id
         WHERE t.id = :t AND t.used_at IS NULL"""), {"t": tid})).mappings().first()
    if row is None or not row["token_enc"]:
        return 0
    raw = decrypt_secret(row["token_enc"])
    await db.execute(text("UPDATE user_tokens SET token_enc = NULL WHERE id = :t"), {"t": tid})
    if not raw:
        return 0
    brand = (await section(db, "branding"))["product_name"]
    app_path = "portal" if row["kind"] == "customer" else "workspace"
    base = get_settings().portal_base_url.rstrip("/")
    if row["purpose"] == "invite":
        link = f"{base}/{app_path}/accept-invite#token={raw}"
        subject = f"You're invited to {brand}"
        body = "\n".join([
            f"Hello {row['display_name']},", "",
            f"You have been invited to {brand} for {row['org']}.",
            f"Set your password using this link (valid until {row['expires_at']:%Y-%m-%d %H:%M} UTC):", "",
            link, "",
            "If you did not expect this invitation you can ignore this e-mail.", ""])
    else:
        link = f"{base}/{app_path}/reset-password#token={raw}"
        subject = f"Reset your {brand} password"
        body = "\n".join([
            f"Hello {row['display_name']},", "",
            "A password reset was requested for your account.",
            f"Choose a new password here (valid until {row['expires_at']:%H:%M} UTC):", "",
            link, "",
            "If you did not request this, ignore this e-mail; your password is unchanged.", ""])
    res = await db.execute(text("""
        INSERT INTO notifications (event_id, user_id, organization_id, channel, subject, body, purpose)
        VALUES (:e, :u, :o, 'email', :s, :b, :p) ON CONFLICT (event_id, user_id, channel) DO NOTHING"""),
        {"e": ev["id"], "u": row["user_id"], "o": row["organization_id"], "s": _one_line(subject), "b": body,
         "p": row["purpose"]})
    return res.rowcount or 0


# Phase 9.1: e-mail categories a user may switch off (in-app notifications are always kept).
PREF_CATEGORIES = {"replies": "Replies and notes", "status": "New requests and status changes",
                   "mentions": "Mentions", "sla": "SLA warnings", "ccb": "Change approvals (CCB)"}


def pref_category(event_type: str) -> str | None:
    if event_type in ("comment.created", "note.created", "attachment.created"):
        return "replies"
    if event_type in ("ticket.created", "ticket.transitioned"):
        return "status"
    if event_type == "mention.created":
        return "mentions"
    if event_type == "sla.threshold":
        return "sla"
    if event_type.startswith("ccb."):
        return "ccb"
    return None


async def _email_wanted(db: AsyncSession, user_id: UUID, event_type: str) -> bool:
    cat = pref_category(event_type)
    if cat is None:
        return True
    prefs = (await db.execute(text("SELECT notification_prefs FROM users WHERE id = :u"), {"u": user_id})).scalar_one_or_none()
    if isinstance(prefs, str):
        prefs = json.loads(prefs)
    return (prefs or {}).get(cat, True) is not False


async def dispatch_event(db: AsyncSession, ev: dict[str, Any]) -> int:
    if ev["aggregate_type"] == "user" and ev["event_type"] in ("user.invite", "user.password_reset"):
        return await _account_mail(db, ev)
    created = 0
    for msg, internal in await build_messages(db, ev):
        if await eligible(db, msg.user_id, await _ticket(db, ev["aggregate_id"]), internal=internal) is None:
            continue
        for ch in msg.channels:
            if ch == "email" and not await _email_wanted(db, msg.user_id, ev["event_type"]):
                continue
            res = await db.execute(text("""
                INSERT INTO notifications (event_id, user_id, organization_id, channel, subject, body)
                SELECT :e, :u, u.organization_id, CAST(:ch AS notify_channel), :s, :b FROM users u WHERE u.id = :u
                ON CONFLICT (event_id, user_id, channel) DO NOTHING"""),
                {"e": ev["id"], "u": msg.user_id, "ch": ch, "s": msg.subject, "b": msg.body})
            created += res.rowcount or 0

    # Outbound webhooks: platform subs get everything; customer-org subs only safe events of their own org.
    subs = (await db.execute(text("""
        SELECT id, organization_id, format, project_id FROM webhook_subscriptions
         WHERE is_active AND :et = ANY(events)
           AND (organization_id IS NULL OR organization_id = :org)"""),
        {"et": ev["event_type"], "org": ev["organization_id"]})).mappings().all()
    t = await _ticket(db, ev["aggregate_id"]) if ev["aggregate_type"] == "ticket" else None
    for s in subs:
        customer_sub = s["organization_id"] is not None
        if customer_sub and ev["event_type"] not in CUSTOMER_SAFE_EVENTS:
            continue
        if customer_sub and ev["event_type"] == "comment.created" and (ev["payload"] or {}).get("is_internal"):
            continue
        if s["project_id"] and (t is None or t.project_id != s["project_id"]):
            continue
        body = await _webhook_body(t, ev, customer_sub)
        if s["format"] in ("slack", "teams"):
            body["chat"] = chat_message(t, ev, customer_sub)
        await db.execute(text("""
            INSERT INTO webhook_deliveries (subscription_id, event_id, event_type, body)
            VALUES (:s, :e, :et, CAST(:b AS jsonb)) ON CONFLICT DO NOTHING"""),
            {"s": s["id"], "e": ev["id"], "et": ev["event_type"], "b": json.dumps(body)})
    return created


async def process_outbox(db: AsyncSession, batch: int = 50) -> int:
    """Claim and dispatch due outbox events. Caller commits."""
    events = (await db.execute(text("""
        SELECT id, event_type, aggregate_type, aggregate_id, organization_id, payload, created_at, attempts
          FROM outbox_events WHERE dispatched_at IS NULL AND available_at <= now()
         ORDER BY created_at LIMIT :n FOR UPDATE SKIP LOCKED"""), {"n": batch})).mappings().all()
    for ev in events:
        ev = dict(ev)
        if isinstance(ev["payload"], str):
            ev["payload"] = json.loads(ev["payload"])
        try:
            async with db.begin_nested():
                await dispatch_event(db, ev)
            await db.execute(text("UPDATE outbox_events SET dispatched_at = now(), attempts = attempts + 1 "
                                  "WHERE id = :id"), {"id": ev["id"]})
        except Exception as e:  # noqa: BLE001 — one bad event must not block the queue
            log.exception("outbox event %s failed", ev["id"])
            attempts = ev["attempts"] + 1
            dead = attempts >= MAX_ATTEMPTS
            await db.execute(text("""
                UPDATE outbox_events SET attempts = :a, last_error = :err,
                       available_at = now() + make_interval(secs => :backoff),
                       dispatched_at = CASE WHEN :dead THEN now() ELSE NULL END WHERE id = :id"""),
                {"a": attempts, "err": f"{'dead: ' if dead else ''}{type(e).__name__}: {e}"[:1000],
                 "backoff": min(2 ** attempts * 5, 3600), "dead": dead, "id": ev["id"]})
    return len(events)


def utcnow() -> dt.datetime:
    return dt.datetime.now(dt.UTC)
