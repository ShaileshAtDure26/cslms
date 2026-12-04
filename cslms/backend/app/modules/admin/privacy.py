"""Phase 8.3 — GDPR right of access (Art. 15): a signed export of everything CSLMS holds about a person.

Contents: profile, roles, sign-in sessions, requests/items the person raised, comments and attachment
metadata they authored, time they logged, notifications sent to them, and audit entries where they
are the actor or the subject. Customers' exports use customer-safe projections (stage labels, never
internal notes). ``manifest.json`` lists the SHA-256 of every file and an HMAC signature so the
recipient (or a regulator) can check that nothing was altered after export.

Scope note written into the archive: internal staff notes *about* a person are not exported
automatically; a complete subject-access response may need a manual review of those notes.
"""

from __future__ import annotations

import csv
import datetime as dt
import hashlib
import hmac
import io
import json
import uuid
import zipfile
from typing import Any

from fastapi import APIRouter, Body
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text

from app.core.audit import audit
from app.core.config import get_settings
from app.core.db import elevated
from app.core.errors import Conflict, Forbidden, NotFound, Unprocessable
from app.core.principal import Ctx, utcnow
from app.models import Status
from app.modules.workflow.fsm import CUSTOMER_STAGE

router = APIRouter(prefix="/api/v1", tags=["privacy"])

SCOPE_NOTE = ("This archive contains the personal data CSLMS holds about you: your account, roles and sessions; "
              "the requests or work items you raised; comments and attachment details you authored; time you logged; "
              "notifications sent to you; and security audit entries about your account. Internal notes written by "
              "staff are not included automatically; ask the data protection contact if you need them reviewed.")


def _key() -> bytes:
    dek = get_settings().data_encryption_key.get_secret_value().encode()
    return hmac.new(dek, b"cslms-data-export-v1", hashlib.sha256).digest()


def _sign(payload: dict[str, Any]) -> str:
    return hmac.new(_key(), json.dumps(payload, sort_keys=True, separators=(",", ":")).encode(), hashlib.sha256).hexdigest()


def _default(v: Any) -> Any:
    if isinstance(v, (dt.datetime, dt.date)):
        return v.isoformat()
    if isinstance(v, uuid.UUID):
        return str(v)
    return str(v)


def _csv(rows: list[dict[str, Any]]) -> bytes:
    if not rows:
        return b""
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=list(rows[0]))
    w.writeheader()
    for r in rows:
        w.writerow({k: ("'" + str(v) if isinstance(v, str) and v[:1] in "=+-@\t\r" else _default(v) if v is not None
                        else "") for k, v in r.items()})
    return buf.getvalue().encode("utf-8-sig")


async def _rows(db, sql: str, **prm: Any) -> list[dict[str, Any]]:
    return [dict(r) for r in (await db.execute(text(sql), prm)).mappings()]


async def build_export(db, subject_id: uuid.UUID, requested_by: uuid.UUID) -> tuple[bytes, str, dict[str, Any]]:
    async with elevated(db):
        user = (await db.execute(text("""
            SELECT u.id, u.email, u.display_name, u.kind::text AS kind, u.status::text AS status, u.timezone,
                   u.mfa_enabled, u.last_login_at, u.created_at, u.updated_at, o.name AS organization, u.organization_id
              FROM users u JOIN organizations o ON o.id = u.organization_id WHERE u.id = :u"""),
            {"u": subject_id})).mappings().first()
        if user is None:
            raise NotFound()
        customer = user["kind"] == "customer"
        data: dict[str, list[dict[str, Any]]] = {
            "roles": await _rows(db, """SELECT role_code AS role, scope_type::text AS scope, valid_from, valid_to
                                        FROM user_roles WHERE user_id = :u ORDER BY valid_from""", u=subject_id),
            "sessions": await _rows(db, """SELECT created_at, expires_at, revoked_at, ip::text AS ip, user_agent
                                           FROM refresh_tokens WHERE user_id = :u ORDER BY created_at""", u=subject_id),
            "requests": await _rows(db, """SELECT key, type::text AS type, status::text AS status, title, description,
                                                  environment_details, business_impact, created_at, updated_at
                                           FROM tickets WHERE reporter_id = :u ORDER BY created_at""", u=subject_id),
            "comments": await _rows(db, f"""SELECT t.key AS item, c.content, c.is_internal, c.created_at
                                            FROM ticket_comments c JOIN tickets t ON t.id = c.ticket_id
                                            WHERE c.author_id = :u {"AND NOT c.is_internal" if customer else ""}
                                            ORDER BY c.created_at""", u=subject_id),   # noqa: S608
            "attachments": await _rows(db, f"""SELECT t.key AS item, a.file_name, a.content_type, a.size_bytes, a.sha256,
                                                      a.created_at
                                               FROM ticket_attachments a JOIN tickets t ON t.id = a.ticket_id
                                               WHERE a.uploader_id = :u {"AND NOT a.is_internal" if customer else ""}
                                               ORDER BY a.created_at""", u=subject_id),   # noqa: S608
            "time_entries": await _rows(db, """SELECT t.key AS item, w.work_date, w.minutes, w.note, w.created_at
                                               FROM work_logs w JOIN tickets t ON t.id = w.ticket_id
                                               WHERE w.user_id = :u ORDER BY w.work_date""", u=subject_id),
            "notifications": await _rows(db, """SELECT channel::text AS channel, subject, status::text AS status,
                                                       created_at, sent_at, read_at
                                                FROM notifications WHERE user_id = :u ORDER BY created_at""",
                                         u=subject_id),
            "audit_entries": await _rows(db, """SELECT created_at, action, entity_type,
                                                       CASE WHEN actor_id = :u THEN 'you' ELSE actor_kind END AS actor,
                                                       ip::text AS ip
                                                FROM audit_logs WHERE actor_id = :u OR entity_id = :u
                                                ORDER BY seq""", u=subject_id),
        }
    if customer:
        for r in data["requests"]:
            r["stage"] = CUSTOMER_STAGE[Status(r.pop("status"))]
        for r in data["comments"]:
            r.pop("is_internal", None)
    profile = {k: v for k, v in dict(user).items() if k != "organization_id"}
    files: dict[str, bytes] = {
        "README.txt": (SCOPE_NOTE + "\n").encode(),
        "profile.json": json.dumps(profile, indent=2, default=_default).encode(),
    }
    for name, rows in data.items():
        files[f"{name}.json"] = json.dumps(rows, indent=2, default=_default).encode()
        if rows and name in ("requests", "comments", "time_entries", "audit_entries", "sessions"):
            files[f"{name}.csv"] = _csv(rows)
    now = utcnow()
    body = {"format": "cslms-data-export/1", "subject": {"id": str(subject_id), "email": user["email"]},
            "generated_at": now.isoformat(), "generated_by": str(requested_by),
            "files": {n: hashlib.sha256(b).hexdigest() for n, b in sorted(files.items())},
            "counts": {n: len(r) for n, r in data.items()}}
    manifest = {**body, "signature": _sign(body)}
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for n, b in files.items():
            z.writestr(n, b)
        z.writestr("manifest.json", json.dumps(manifest, indent=2))
    fname = f"cslms-personal-data-{user['email'].split('@')[0]}-{now:%Y%m%d}.zip"
    return buf.getvalue(), fname, manifest


def _zip_response(content: bytes, fname: str) -> Response:
    return Response(content, media_type="application/zip",
                    headers={"Content-Disposition": f'attachment; filename="{fname}"'})   # no-store set globally


@router.get("/auth/me/data-export", summary="Download all personal data CSLMS holds about me (GDPR Art. 15)")
async def my_export(ctx: Ctx):
    content, fname, manifest = await build_export(ctx.db, ctx.principal.user_id, ctx.principal.user_id)
    await audit(ctx.db, actor_id=ctx.principal.user_id, actor_kind=ctx.principal.kind, action="gdpr.export",
                entity_type="user", entity_id=ctx.principal.user_id, organization_id=ctx.principal.organization_id,
                after={"self": True, "counts": manifest["counts"]}, ip=ctx.ip)
    return _zip_response(content, fname)


@router.get("/users/{user_id}/data-export", summary="Export a person's data on their behalf (administrators)")
async def user_export(ctx: Ctx, user_id: uuid.UUID):
    from app.modules.admin.router import manageable_user
    u = await manageable_user(ctx, user_id)            # platform admins: anyone; customer admins: own org; else 404
    content, fname, manifest = await build_export(ctx.db, u.id, ctx.principal.user_id)
    await audit(ctx.db, actor_id=ctx.principal.user_id, actor_kind=ctx.principal.kind, action="gdpr.export",
                entity_type="user", entity_id=u.id, organization_id=u.organization_id,
                after={"self": False, "counts": manifest["counts"]}, ip=ctx.ip)
    return _zip_response(content, fname)


@router.post("/data-exports/verify", summary="Check that an export's manifest was produced by this CSLMS and not altered")
async def verify_export(ctx: Ctx, manifest: dict[str, Any] = Body(...)):
    sig = str(manifest.get("signature", ""))
    body = {k: v for k, v in manifest.items() if k != "signature"}
    return {"valid": hmac.compare_digest(sig, _sign(body))}


# =========================================================================
# Phase 8.4 — right to erasure (anonymisation), legal hold, retention
# =========================================================================
#
# Erasure anonymises rather than deletes. The person's account keeps its id (so tickets, time and the
# audit trail stay consistent) but every identifier is removed: e-mail, name, password, MFA, SSO and
# directory links, sessions, notifications, watch lists and saved filters; authored comments are
# redacted unless the administrator chooses otherwise. The append-only, hash-chained audit log is never
# rewritten (that would destroy its tamper evidence), so its entries become pseudonymous (they point to
# an anonymised account) and are retained under GDPR Art. 17(3)(b)/(e) (legal obligation, legal claims).
# A legal hold on the person or their organisation blocks erasure and automatic retention.

REDACTED = "[Removed at the request of the author]"


async def held(db, user_id: uuid.UUID) -> str | None:
    row = (await db.execute(text("""SELECT coalesce(u.legal_hold_reason, o.legal_hold_reason) FROM users u
        JOIN organizations o ON o.id = u.organization_id WHERE u.id = :u"""), {"u": user_id})).first()
    return row[0] if row else None


async def anonymise(db, user_id: uuid.UUID, *, actor_id: uuid.UUID | None, redact_comments: bool,
                    reason: str, ip: str | None = None) -> dict[str, int]:
    """Must run in system (or elevated) context. An already-erased account is refused."""
    row = (await db.execute(text("SELECT organization_id, erased_at, kind::text AS kind FROM users WHERE id = :u FOR UPDATE"),
                            {"u": user_id})).mappings().first()
    if row is None:
        raise NotFound()
    if row["erased_at"] is not None:
        raise Conflict("This person's data has already been erased")
    if row["kind"] == "service":
        raise Unprocessable("Service accounts hold no personal data; revoke them instead")
    hold = await held(db, user_id)
    if hold:
        raise Conflict(f"Legal hold in place: {hold}")
    tag = user_id.hex[:6].upper()
    counts: dict[str, int] = {}

    async def run(name: str, sql: str) -> None:
        res = await db.execute(text(sql), {"u": user_id})
        counts[name] = res.rowcount or 0

    await db.execute(text("""UPDATE users SET email = 'erased-' || id::text || '@erased.invalid',
        display_name = :n, password_hash = NULL, mfa_secret = NULL, mfa_enabled = false, external_idp_id = NULL,
        external_subject = NULL, scim_external_id = NULL, status = 'deactivated', timezone = 'UTC',
        failed_logins = 0, locked_until = NULL, last_login_at = NULL, erased_at = now() WHERE id = :u"""),
        {"u": user_id, "n": f"Former user {tag}"})
    await run("sessions", "DELETE FROM refresh_tokens WHERE user_id = :u")
    await run("account_links", "DELETE FROM user_tokens WHERE user_id = :u")
    await run("notifications", "DELETE FROM notifications WHERE user_id = :u")
    await run("watching", "DELETE FROM ticket_watchers WHERE user_id = :u")
    await run("saved_filters", "DELETE FROM saved_searches WHERE owner_id = :u")
    await run("roles", "DELETE FROM user_roles WHERE user_id = :u")
    await run("time_notes", "UPDATE work_logs SET note = '' WHERE user_id = :u AND note <> ''")
    if redact_comments:
        res = await db.execute(text("UPDATE ticket_comments SET content = :r, edited_at = now() "
                                    "WHERE author_id = :u AND content <> :r"), {"u": user_id, "r": REDACTED})
        counts["comments_redacted"] = res.rowcount or 0
    await audit(db, actor_id=actor_id, actor_kind="staff" if actor_id else "system", action="gdpr.erasure",
                entity_type="user", entity_id=user_id, organization_id=row["organization_id"],
                after={"reason": reason[:200], "redact_comments": redact_comments, **counts}, ip=ip)
    return counts


class EraseIn(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    confirm_email: str = Field(min_length=3, max_length=320)     # type the person's e-mail to confirm
    reason: str = Field(min_length=5, max_length=200)
    redact_comments: bool = True


@router.post("/users/{user_id}/erase", summary="Right to erasure: anonymise a person (irreversible)")
async def erase_user(ctx: Ctx, user_id: uuid.UUID, body: EraseIn):
    p = ctx.principal
    p.require("user.manage")
    if user_id == p.user_id:
        raise Forbidden("You cannot erase your own account")
    async with elevated(ctx.db):
        email = (await ctx.db.execute(text("SELECT email FROM users WHERE id = :u"), {"u": user_id})).scalar_one_or_none()
        if email is None:
            raise NotFound()
        if email.lower() != body.confirm_email.lower():
            raise Unprocessable("The confirmation e-mail does not match this person")
        counts = await anonymise(ctx.db, user_id, actor_id=p.user_id, redact_comments=body.redact_comments,
                                 reason=body.reason, ip=ctx.ip)
    return {"erased": True, "removed": counts}


class HoldIn(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    reason: str | None = Field(default=None, min_length=5, max_length=500)    # null lifts the hold


@router.put("/users/{user_id}/legal-hold", summary="Place or lift a legal hold on a person")
async def user_hold(ctx: Ctx, user_id: uuid.UUID, body: HoldIn):
    ctx.principal.require("user.manage")
    async with elevated(ctx.db):
        res = await ctx.db.execute(text("UPDATE users SET legal_hold_reason = :r WHERE id = :u RETURNING organization_id"),
                                   {"r": body.reason, "u": user_id})
        org = res.scalar_one_or_none()
    if org is None:
        raise NotFound()
    await audit(ctx.db, actor_id=ctx.principal.user_id, actor_kind="staff",
                action="legal_hold.set" if body.reason else "legal_hold.lift", entity_type="user", entity_id=user_id,
                organization_id=org, after={"reason": body.reason}, ip=ctx.ip)
    return {"legal_hold": body.reason}


@router.put("/organizations/{org_id}/legal-hold", summary="Place or lift a legal hold on a whole organisation")
async def org_hold(ctx: Ctx, org_id: uuid.UUID, body: HoldIn):
    ctx.principal.require("org.manage")
    async with elevated(ctx.db):
        res = await ctx.db.execute(text("UPDATE organizations SET legal_hold_reason = :r WHERE id = :o RETURNING id"),
                                   {"r": body.reason, "o": org_id})
        if res.first() is None:
            raise NotFound()
    await audit(ctx.db, actor_id=ctx.principal.user_id, actor_kind="staff",
                action="legal_hold.set" if body.reason else "legal_hold.lift", entity_type="organization",
                entity_id=org_id, organization_id=org_id, after={"reason": body.reason}, ip=ctx.ip)
    return {"legal_hold": body.reason}


@router.get("/users/{user_id}/privacy", summary="Erasure and legal-hold state of a person")
async def privacy_state(ctx: Ctx, user_id: uuid.UUID):
    ctx.principal.require("user.manage")
    async with elevated(ctx.db):
        row = (await ctx.db.execute(text("""SELECT u.erased_at, u.legal_hold_reason AS user_hold,
            o.legal_hold_reason AS org_hold FROM users u JOIN organizations o ON o.id = u.organization_id
            WHERE u.id = :u"""), {"u": user_id})).mappings().first()
    if row is None:
        raise NotFound()
    return dict(row)


async def apply_retention(db) -> int:
    """Worker step (system context, hourly). Returns the number of records removed or anonymised."""
    from app.core import settings_store
    pol = await settings_store.section(db, "retention")
    done: dict[str, int] = {}

    async def run(name: str, sql: str, **prm: Any) -> None:
        res = await db.execute(text(sql), prm)
        if res.rowcount:
            done[name] = res.rowcount

    await run("sessions", """DELETE FROM refresh_tokens WHERE (revoked_at IS NOT NULL OR expires_at < now())
        AND created_at < now() - make_interval(days => :d)
        AND user_id NOT IN (SELECT u.id FROM users u JOIN organizations o ON o.id = u.organization_id
          WHERE u.legal_hold_reason IS NOT NULL OR o.legal_hold_reason IS NOT NULL)""", d=int(pol["session_days"]))
    await run("notifications", """DELETE FROM notifications WHERE status <> 'pending'
        AND created_at < now() - make_interval(days => :d)
        AND user_id NOT IN (SELECT u.id FROM users u JOIN organizations o ON o.id = u.organization_id
          WHERE u.legal_hold_reason IS NOT NULL OR o.legal_hold_reason IS NOT NULL)""", d=int(pol["notification_days"]))
    await run("account_links", """DELETE FROM user_tokens WHERE (used_at IS NOT NULL OR expires_at < now())
        AND created_at < now() - make_interval(days => :d)""", d=int(pol["token_days"]))
    await run("sso_states", "DELETE FROM sso_login_states WHERE created_at < now() - interval '1 day'")
    days = int(pol["deactivated_user_days"])
    if days > 0:
        ids = (await db.execute(text("""SELECT u.id FROM users u JOIN organizations o ON o.id = u.organization_id
            WHERE u.status = 'deactivated' AND u.erased_at IS NULL AND u.kind <> 'service'
              AND u.updated_at < now() - make_interval(days => :d)
              AND u.legal_hold_reason IS NULL AND o.legal_hold_reason IS NULL
            ORDER BY u.updated_at LIMIT 100"""), {"d": days})).scalars().all()
        for uid in ids:
            await anonymise(db, uid, actor_id=None, redact_comments=False,
                            reason=f"retention: deactivated for more than {days} days")
        if ids:
            done["people_anonymised"] = len(ids)
    if done:
        await audit(db, actor_id=None, actor_kind="system", action="retention.run", entity_type="system_settings",
                    entity_id=None, organization_id=None, after=done)
    return sum(done.values())
