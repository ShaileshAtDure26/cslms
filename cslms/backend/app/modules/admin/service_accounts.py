"""Service accounts & personal access tokens for CI/CD (QA-04 ingest, REL-04 deploy hooks).

* A service account is a ``service``-kind user in the internal org holding ONE
  staff role (e.g. ``qa_engineer`` for test ingest, ``release_manager`` for
  deployment hooks), optionally scoped to one project. It cannot log in.
* Tokens: ``cslms_pat_<8-char prefix>_<secret>``; only the SHA-256 is stored;
  shown once; expire (max 365 days); revocable; last use tracked.
"""

from __future__ import annotations

import datetime as dt
import re
import secrets
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, status
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import audit
from app.core.errors import NotFound, Unprocessable
from app.core.principal import Ctx, utcnow
from app.core.rbac import STAFF_ROLES
from app.core.security import sha256_hex

router = APIRouter(prefix="/api/v1", tags=["service-accounts"])
TOKEN_PREFIX = "cslms_pat_"
_TOKEN_RE = re.compile(r"^cslms_pat_[A-Za-z0-9]{8}_[A-Za-z0-9_\-]{30,80}$")
ALLOWED_ROLES = sorted(STAFF_ROLES - {"system_admin", "auditor"})


class AccountIn(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: str = Field(min_length=3, max_length=60, pattern=r"^[A-Za-z0-9 ._\-]+$")
    role: str
    scope_type: Literal["global", "project"] = "project"
    project_id: UUID | None = None

    @model_validator(mode="after")
    def _check(self) -> AccountIn:
        if self.role not in ALLOWED_ROLES:
            raise ValueError(f"role must be one of {ALLOWED_ROLES}")
        if (self.scope_type == "project") != (self.project_id is not None):
            raise ValueError("project scope requires project_id (and only then)")
        return self


class TokenIn(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=100)
    expires_days: int = Field(default=90, ge=1, le=365)


@router.post("/service-accounts", status_code=status.HTTP_201_CREATED)
async def create_account(ctx: Ctx, body: AccountIn):
    p = ctx.principal
    p.require("admin.config")
    if body.project_id and not (await ctx.db.execute(text("SELECT 1 FROM projects WHERE id = :p"),
                                                     {"p": body.project_id})).first():
        raise NotFound()
    slug = re.sub(r"[^a-z0-9]+", "-", body.name.lower()).strip("-")
    uid = (await ctx.db.execute(text("""
        INSERT INTO users (organization_id, email, display_name, kind, status)
        VALUES (:o, :e, :n, 'service', 'active') RETURNING id"""),
        {"o": p.internal_org_id, "e": f"svc-{slug}-{secrets.token_hex(3)}@service.cslms.invalid",
         "n": f"[service] {body.name}"})).scalar_one()
    await ctx.db.execute(text("""INSERT INTO user_roles (user_id, role_code, scope_type, scope_id, granted_by)
                                 VALUES (:u, :r, CAST(:st AS scope_type), :sid, :by)"""),
                         {"u": uid, "r": body.role, "st": body.scope_type, "sid": body.project_id, "by": p.user_id})
    await audit(ctx.db, actor_id=p.user_id, actor_kind="staff", action="service_account.create", entity_type="user",
                entity_id=uid, organization_id=p.internal_org_id, after=body.model_dump(mode="json"), ip=ctx.ip)
    return {"id": uid, **body.model_dump(mode="json")}


@router.get("/service-accounts")
async def list_accounts(ctx: Ctx):
    ctx.principal.require("admin.config")
    rows = (await ctx.db.execute(text("""
        SELECT u.id, u.display_name, u.status::text AS status, ur.role_code AS role, ur.scope_type::text AS scope_type,
               ur.scope_id AS project_id,
               (SELECT json_agg(json_build_object('id', t.id, 'name', t.name, 'prefix', t.prefix,
                        'expires_at', t.expires_at, 'last_used_at', t.last_used_at, 'revoked', t.revoked_at IS NOT NULL)
                        ORDER BY t.created_at) FROM api_tokens t WHERE t.user_id = u.id) AS tokens
          FROM users u LEFT JOIN user_roles ur ON ur.user_id = u.id
         WHERE u.kind = 'service' AND u.email LIKE '%@service.cslms.invalid' ORDER BY u.display_name"""))).mappings()
    return [dict(r) for r in rows]


@router.post("/service-accounts/{account_id}/tokens", status_code=status.HTTP_201_CREATED)
async def create_token(ctx: Ctx, account_id: UUID, body: TokenIn):
    p = ctx.principal
    p.require("admin.config")
    kind = (await ctx.db.execute(text("SELECT kind::text FROM users WHERE id = :u"), {"u": account_id})).scalar_one_or_none()
    if kind != "service":
        raise Unprocessable("Tokens can only be issued to service accounts")
    prefix = secrets.token_hex(4)
    token = f"{TOKEN_PREFIX}{prefix}_{secrets.token_urlsafe(36)}"
    expires = utcnow() + dt.timedelta(days=body.expires_days)
    tid = (await ctx.db.execute(text("""
        INSERT INTO api_tokens (user_id, name, prefix, token_hash, expires_at, created_by)
        VALUES (:u, :n, :p, :h, :e, :by) RETURNING id"""),
        {"u": account_id, "n": body.name, "p": f"pat_{prefix}",
         "h": sha256_hex(token), "e": expires, "by": p.user_id})).scalar_one()
    await audit(ctx.db, actor_id=p.user_id, actor_kind="staff", action="api_token.create", entity_type="api_token",
                entity_id=tid, organization_id=p.internal_org_id,
                after={"account": str(account_id), "name": body.name, "expires_at": expires.isoformat()}, ip=ctx.ip)
    return {"id": tid, "name": body.name, "expires_at": expires, "token": token,
            "note": "Store this token now; it cannot be shown again."}


@router.delete("/api-tokens/{token_id}", status_code=204, response_model=None)
async def revoke_token(ctx: Ctx, token_id: UUID) -> None:
    ctx.principal.require("admin.config")
    res = await ctx.db.execute(text("UPDATE api_tokens SET revoked_at = now() WHERE id = :t AND revoked_at IS NULL "
                                    "RETURNING id"), {"t": token_id})
    if res.first() is None:
        raise NotFound()
    await audit(ctx.db, actor_id=ctx.principal.user_id, actor_kind="staff", action="api_token.revoke",
                entity_type="api_token", entity_id=token_id, organization_id=None, ip=ctx.ip)


async def user_for_token(db: AsyncSession, token: str) -> UUID | None:
    """SYSTEM context required. Returns the service user for a valid token, else None."""
    if not _TOKEN_RE.match(token):
        return None
    row = (await db.execute(text("""
        SELECT t.id, t.user_id, t.last_used_at FROM api_tokens t JOIN users u ON u.id = t.user_id
         WHERE t.token_hash = :h AND t.revoked_at IS NULL AND t.expires_at > now()
           AND u.kind = 'service' AND u.status = 'active'"""), {"h": sha256_hex(token)})).mappings().first()
    if row is None:
        return None
    if row["last_used_at"] is None or utcnow() - row["last_used_at"] > dt.timedelta(minutes=5):
        await db.execute(text("UPDATE api_tokens SET last_used_at = now() WHERE id = :t"), {"t": row["id"]})
    return row["user_id"]
