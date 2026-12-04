"""Channel delivery: SMTP e-mail and signed outbound webhooks (NOT-01).

Webhooks: HMAC-SHA256 over ``"{timestamp}.{body}"`` in header
``X-CSLMS-Signature: t=<ts>,v1=<hex>``; receivers reject if |now-t| > 300 s.
SSRF guard: https only, no redirects, target must not resolve to a private,
loopback, link-local, multicast or reserved address (unless explicitly allowed).
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import ipaddress
import json
import logging
import smtplib
import socket
import time
from email.message import EmailMessage
from urllib.parse import urlsplit

import httpx
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.security import decrypt_secret

log = logging.getLogger("cslms.delivery")
MAX_ATTEMPTS = 8


# ------------------------------------------------------------------- e-mail

def _send_smtp(to: str, subject: str, body: str) -> None:
    s = get_settings()
    msg = EmailMessage()
    msg["From"], msg["To"], msg["Subject"] = s.mail_from, to, subject
    msg.set_content(body)
    with smtplib.SMTP(s.smtp_host, s.smtp_port, timeout=15) as smtp:
        if s.smtp_starttls:
            smtp.starttls()
        if s.smtp_username:
            smtp.login(s.smtp_username, s.smtp_password.get_secret_value())
        smtp.send_message(msg)


async def deliver_emails(db: AsyncSession, batch: int = 50) -> int:
    s = get_settings()
    rows = (await db.execute(text("""
        SELECT n.id, n.subject, n.body, n.attempts, n.purpose, u.email, u.status::text AS ustatus
          FROM notifications n JOIN users u ON u.id = n.user_id
         WHERE n.status = 'pending' AND n.channel = 'email'
         ORDER BY n.created_at LIMIT :n FOR UPDATE OF n SKIP LOCKED"""), {"n": batch})).mappings().all()
    for r in rows:
        account_mail = r["purpose"] != "activity"          # invite / reset: allowed for invited users
        allowed = r["ustatus"] == "active" or (account_mail and r["ustatus"] == "invited")
        redact = ", body = '[link redacted after delivery]'" if account_mail else ""
        if not s.smtp_host or not allowed:
            await db.execute(text("UPDATE notifications SET status = 'suppressed'" + redact +  # noqa: S608
                                  " WHERE id = :id"), {"id": r["id"]})
            continue
        try:
            await asyncio.to_thread(_send_smtp, r["email"], r["subject"], r["body"])
            sent_sql = "UPDATE notifications SET status = 'sent', sent_at = now(), attempts = attempts + 1"
            await db.execute(text(sent_sql + redact + " WHERE id = :id"), {"id": r["id"]})  # noqa: S608 — constant
        except Exception as e:  # noqa: BLE001
            log.warning("smtp delivery failed for %s: %s", r["id"], e)
            await db.execute(text("""UPDATE notifications SET attempts = attempts + 1,
                                     status = CASE WHEN attempts + 1 >= :m THEN 'failed' ELSE 'pending' END::delivery_status
                                     WHERE id = :id"""), {"id": r["id"], "m": MAX_ATTEMPTS})
    return len(rows)


# ----------------------------------------------------------------- webhooks

class UnsafeTarget(Exception):
    pass


def check_target(url: str) -> None:
    parts = urlsplit(url)
    if parts.scheme != "https" or not parts.hostname:
        raise UnsafeTarget("webhook URL must be https")
    if get_settings().webhook_allow_private_targets:
        return
    for info in socket.getaddrinfo(parts.hostname, parts.port or 443, proto=socket.IPPROTO_TCP):
        ip = ipaddress.ip_address(info[4][0])
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_multicast or ip.is_reserved \
                or ip.is_unspecified:
            raise UnsafeTarget(f"webhook target resolves to a non-public address ({ip})")


CHAT_HOSTS = {
    "slack": ("hooks.slack.com",),
    # Teams: Power Automate / Workflows webhooks (current) and legacy Office 365 connectors.
    "teams": (".logic.azure.com", ".powerplatform.com", ".webhook.office.com"),
}


def check_chat_target(fmt: str, url: str) -> None:
    """Chat URLs may only point at the official Slack / Microsoft endpoints (plus the public-IP guard)."""
    host = (urlsplit(url).hostname or "").lower()
    allowed = CHAT_HOSTS[fmt]
    if not any(host == a or (a.startswith(".") and host.endswith(a)) for a in allowed):
        raise UnsafeTarget(f"{fmt} webhook must point to {', '.join(a.lstrip('.') for a in allowed)}")
    check_target(url)


def chat_payload(fmt: str, msg: dict[str, str]) -> dict:
    title, text_, url = msg.get("title", "CSLMS"), msg.get("text", ""), msg.get("url", "")
    if fmt == "slack":
        line = f"*{title}*" + (f"\n{text_}" if text_ else "") + (f"\n<{url}|Open in CSLMS>" if url else "")
        return {"text": line, "unrestricted": False}
    card = {"type": "AdaptiveCard", "$schema": "http://adaptivecards.io/schemas/adaptive-card.json", "version": "1.4",
            "body": [{"type": "TextBlock", "text": title, "weight": "Bolder", "wrap": True},
                     {"type": "TextBlock", "text": text_, "wrap": True, "isSubtle": True}],
            "actions": [{"type": "Action.OpenUrl", "title": "Open in CSLMS", "url": url}] if url else []}
    return {"type": "message", "attachments": [{"contentType": "application/vnd.microsoft.card.adaptive",
                                                 "content": card}]}


def sign(secret: str, body: bytes, ts: int | None = None) -> str:
    ts = ts or int(time.time())
    mac = hmac.new(secret.encode(), f"{ts}.".encode() + body, hashlib.sha256).hexdigest()
    return f"t={ts},v1={mac}"


async def deliver_webhooks(db: AsyncSession, batch: int = 20, client: httpx.AsyncClient | None = None) -> int:
    rows = (await db.execute(text("""
        SELECT d.id, d.body, d.attempts, d.event_id, d.event_type, s.url, s.secret, s.format
          FROM webhook_deliveries d JOIN webhook_subscriptions s ON s.id = d.subscription_id
         WHERE d.status = 'pending' AND d.next_attempt_at <= now() AND s.is_active
         ORDER BY d.next_attempt_at LIMIT :n FOR UPDATE OF d SKIP LOCKED"""), {"n": batch})).mappings().all()
    own = client is None
    client = client or httpx.AsyncClient(timeout=5.0, follow_redirects=False)
    try:
        for r in rows:
            body = (r["body"] if isinstance(r["body"], str) else json.dumps(r["body"], sort_keys=True)).encode()
            code, err = None, None
            try:
                if r["format"] in ("slack", "teams"):
                    target = decrypt_secret(r["secret"]) or ""          # the chat URL is the credential
                    await asyncio.to_thread(check_chat_target, r["format"], target)
                    resp = await client.post(target, json=chat_payload(r["format"], json.loads(body).get("chat") or {}))
                else:
                    await asyncio.to_thread(check_target, r["url"])
                    secret = decrypt_secret(r["secret"]) or ""
                    resp = await client.post(r["url"], content=body, headers={
                        "Content-Type": "application/json", "X-CSLMS-Event": r["event_type"],
                        "X-CSLMS-Delivery": str(r["id"]), "X-CSLMS-Signature": sign(secret, body)})
                code = resp.status_code
                ok = 200 <= code < 300
                if not ok:
                    err = f"HTTP {code}"
            except UnsafeTarget as e:
                ok, err = False, str(e)
                await db.execute(text("UPDATE webhook_deliveries SET status = 'failed', last_error = :e, "
                                      "attempts = attempts + 1 WHERE id = :id"), {"e": err, "id": r["id"]})
                continue
            except httpx.HTTPError as e:
                ok, err = False, type(e).__name__
            attempts = r["attempts"] + 1
            if ok:
                await db.execute(text("""UPDATE webhook_deliveries SET status = 'sent', delivered_at = now(),
                                         attempts = :a, response_code = :c, last_error = NULL WHERE id = :id"""),
                                 {"a": attempts, "c": code, "id": r["id"]})
            else:
                await db.execute(text("""
                    UPDATE webhook_deliveries SET attempts = :a, response_code = :c, last_error = :e,
                           status = CASE WHEN :a >= :m THEN 'failed' ELSE 'pending' END::delivery_status,
                           next_attempt_at = now() + make_interval(secs => :b) WHERE id = :id"""),
                    {"a": attempts, "c": code, "e": err, "m": MAX_ATTEMPTS, "b": min(30 * 2 ** attempts, 6 * 3600),
                     "id": r["id"]})
    finally:
        if own:
            await client.aclose()
    return len(rows)
