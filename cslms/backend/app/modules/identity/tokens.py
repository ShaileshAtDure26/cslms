"""Single-use account tokens: invitations and password resets.

* Raw token = 256-bit urlsafe random; DB stores its SHA-256 (lookup) and, until the
  e-mail has been rendered by the outbox dispatcher, a Fernet-encrypted copy.
* Issuing a new token of the same purpose invalidates earlier unused ones.
* Consumption is atomic (row lock) and single-use; expired/used tokens are rejected
  with one generic message (no account enumeration).
"""

from __future__ import annotations

import datetime as dt
import secrets
import uuid
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import emit
from app.core.db import elevated
from app.core.security import encrypt_secret, sha256_hex

INVALID = "This link is invalid or has expired. Ask for a new one."


async def issue(db: AsyncSession, *, user_id: UUID, organization_id: UUID, purpose: str, valid_for: dt.timedelta,
                created_by: UUID | None) -> UUID:
    """Create a token and queue its e-mail. Caller's context must be able to see the org."""
    raw = secrets.token_urlsafe(32)
    tid = uuid.uuid4()
    # Token rows are platform-owned (system-only RLS); the caller has already been authorised
    # to administer this user, so the bookkeeping runs elevated. Earlier unused tokens of the
    # same purpose are invalidated so only the newest link works.
    async with elevated(db):
        await db.execute(text("""UPDATE user_tokens SET used_at = now(), token_enc = NULL
                                  WHERE user_id = :u AND purpose = CAST(:p AS user_token_purpose) AND used_at IS NULL"""),
                         {"u": user_id, "p": purpose})
        await db.execute(text("""
            INSERT INTO user_tokens (id, user_id, organization_id, purpose, token_hash, token_enc, expires_at, created_by)
            VALUES (:id, :u, :o, CAST(:p AS user_token_purpose), :h, :enc, now() + make_interval(secs => :secs), :by)"""),
            {"id": tid, "u": user_id, "o": organization_id, "p": purpose, "h": sha256_hex(raw),
             "enc": encrypt_secret(raw), "secs": int(valid_for.total_seconds()), "by": created_by})
    await emit(db, event_type=f"user.{purpose}", aggregate_type="user", aggregate_id=user_id,
               organization_id=organization_id, payload={"token_id": str(tid)})
    return tid


async def peek(db: AsyncSession, raw: str, purpose: str) -> dict | None:
    """SYSTEM context. Valid, unused token -> user/org info; else None."""
    if not raw or len(raw) > 100:
        return None
    row = (await db.execute(text("""
        SELECT t.id, t.user_id, u.email, u.display_name, u.status::text AS status, o.name AS organization_name,
               t.organization_id,
               u.kind::text AS kind
          FROM user_tokens t JOIN users u ON u.id = t.user_id JOIN organizations o ON o.id = t.organization_id
         WHERE t.token_hash = :h AND t.purpose = CAST(:p AS user_token_purpose)
           AND t.used_at IS NULL AND t.expires_at > now() AND o.is_active"""),
        {"h": sha256_hex(raw), "p": purpose})).mappings().first()
    return dict(row) if row else None


async def consume(db: AsyncSession, raw: str, purpose: str) -> dict | None:
    """SYSTEM context. Atomically mark the token used; returns its row or None."""
    row = (await db.execute(text("""
        UPDATE user_tokens SET used_at = now(), token_enc = NULL
         WHERE token_hash = :h AND purpose = CAST(:p AS user_token_purpose) AND used_at IS NULL AND expires_at > now()
        RETURNING id, user_id, organization_id"""), {"h": sha256_hex(raw), "p": purpose})).mappings().first()
    return dict(row) if row else None
