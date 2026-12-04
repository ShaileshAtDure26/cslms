"""Phase 8.2 — automatic user provisioning with SCIM 2.0 (RFC 7643/7644).

Who uses it: the customer's (or the vendor's own) identity directory — Microsoft Entra ID, Okta,
OneLogin, JumpCloud — creates, updates and deactivates CSLMS accounts so leavers lose access at once.

Rules
-----
* Authentication: per-organisation bearer tokens ``cslms_scim_<prefix>_<secret>`` (SHA-256 stored,
  shown once, expiring, revocable). A token can only ever see and change *its own* organisation:
  every query below is filtered by that organisation id, in addition to the uniform 404 for others.
* Removal deactivates; it never deletes (the audit trail must keep its subjects). Deactivated or
  suspended users are refused on their very next request, because each request re-loads the user.
* Groups are CSLMS roles. Customer organisations: end-users and admins. The vendor organisation:
  staff roles except System Administrator, which is only ever granted inside CSLMS.
* Every change is audited with the SCIM token as the actor reference.
"""

from __future__ import annotations

import datetime as dt
import re
import secrets
import uuid
from collections.abc import AsyncIterator
from typing import Annotated, Any

from fastapi import APIRouter, Body, Depends, FastAPI, Query, Request
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text

from app.core.audit import audit
from app.core.config import get_settings
from app.core.db import SYSTEM_CONTEXT, bind_context, get_sessionmaker
from app.core.errors import NotFound
from app.core.principal import Ctx, utcnow
from app.core.rbac import ROLES
from app.core.security import sha256_hex

SCIM_PREFIX = "cslms_scim_"
CT = "application/scim+json"
USER_SCHEMA = "urn:ietf:params:scim:schemas:core:2.0:User"
GROUP_SCHEMA = "urn:ietf:params:scim:schemas:core:2.0:Group"
LIST_SCHEMA = "urn:ietf:params:scim:api:messages:2.0:ListResponse"
ERROR_SCHEMA = "urn:ietf:params:scim:api:messages:2.0:Error"
PATCH_SCHEMA = "urn:ietf:params:scim:api:messages:2.0:PatchOp"
NOT_VIA_SCIM = {"system_admin"}

router = APIRouter(prefix="/scim/v2", tags=["scim"])
admin_router = APIRouter(prefix="/api/v1", tags=["admin"])


class ScimError(Exception):
    def __init__(self, status: int, detail: str, scim_type: str | None = None):
        super().__init__(detail)
        self.status, self.detail, self.scim_type = status, detail, scim_type


def install(app: FastAPI) -> None:
    @app.exception_handler(ScimError)
    async def _scim_error(_: Request, exc: ScimError) -> JSONResponse:
        body = {"schemas": [ERROR_SCHEMA], "status": str(exc.status), "detail": exc.detail}
        if exc.scim_type:
            body["scimType"] = exc.scim_type
        return JSONResponse(body, status_code=exc.status, media_type=CT)


def scim(body: Any, status: int = 200, headers: dict[str, str] | None = None) -> JSONResponse:
    return JSONResponse(body, status_code=status, media_type=CT, headers=headers)


# ------------------------------------------------------------------ auth

class ScimCtx:
    def __init__(self, db, org: dict[str, Any], token_id: uuid.UUID, request: Request):
        self.db, self.org, self.token_id = db, org, token_id
        self.org_id: uuid.UUID = org["id"]
        self.ip = request.client.host if request.client else None
        self.base = get_settings().portal_base_url.rstrip("/") + "/scim/v2"


async def scim_ctx(request: Request) -> AsyncIterator[ScimCtx]:
    auth = request.headers.get("authorization", "")
    raw = auth[7:].strip() if auth.lower().startswith("bearer ") else ""
    if not raw.startswith(SCIM_PREFIX):
        raise ScimError(401, "A valid SCIM bearer token is required")
    async with get_sessionmaker()() as db:
        async with db.begin():
            await bind_context(db, SYSTEM_CONTEXT)
            row = (await db.execute(text("""
                SELECT t.id AS token_id, o.id, o.name, o.kind::text AS kind, o.is_active, o.settings
                  FROM scim_tokens t JOIN organizations o ON o.id = t.organization_id
                 WHERE t.token_hash = :h AND t.revoked_at IS NULL AND t.expires_at > now()"""),
                {"h": sha256_hex(raw)})).mappings().first()
            if row is None or not row["is_active"]:
                raise ScimError(401, "A valid SCIM bearer token is required")
            await db.execute(text("UPDATE scim_tokens SET last_used_at = now() WHERE id = :i"), {"i": row["token_id"]})
            yield ScimCtx(db, dict(row), row["token_id"], request)


S = Annotated[ScimCtx, Depends(scim_ctx)]


# --------------------------------------------------------------- groups

def role_groups(org_kind: str) -> dict[str, str]:
    """SCIM group id (= role code) → display name, for the roles a directory may assign."""
    kind = "customer" if org_kind == "customer" else "staff"
    return {code: f"CSLMS {r.name}" for code, r in ROLES.items()
            if r.principal_kind == kind and code not in NOT_VIA_SCIM}


def _grant_scope(c: ScimCtx) -> tuple[str, uuid.UUID | None]:
    return ("organization", c.org_id) if c.org["kind"] == "customer" else ("global", None)


# ----------------------------------------------------------- user helpers

def _iso(v: dt.datetime | None) -> str | None:
    return v.isoformat().replace("+00:00", "Z") if v else None


async def _user_row(c: ScimCtx, uid: str) -> dict[str, Any]:
    try:
        u = uuid.UUID(uid)
    except ValueError:
        raise ScimError(404, "User not found") from None
    row = (await c.db.execute(text("""SELECT * FROM users WHERE id = :u AND organization_id = :o AND kind <> 'service'"""),
                              {"u": u, "o": c.org_id})).mappings().first()
    if row is None:
        raise ScimError(404, "User not found")
    return dict(row)


async def _user_out(c: ScimCtx, u: dict[str, Any]) -> dict[str, Any]:
    groups = role_groups(c.org["kind"])
    roles = (await c.db.execute(text("""SELECT DISTINCT role_code FROM user_roles WHERE user_id = :u
        AND valid_from <= clock_timestamp() AND (valid_to IS NULL OR valid_to > clock_timestamp())"""),
        {"u": u["id"]})).scalars()
    out = {"schemas": [USER_SCHEMA], "id": str(u["id"]), "userName": u["email"], "displayName": u["display_name"],
           "name": {"formatted": u["display_name"]}, "emails": [{"value": u["email"], "type": "work", "primary": True}],
           "active": u["status"] in ("active", "invited"),
           "groups": [{"value": r, "display": groups[r]} for r in roles if r in groups],
           "meta": {"resourceType": "User", "created": _iso(u["created_at"]), "lastModified": _iso(u["updated_at"]),
                    "location": f"{c.base}/Users/{u['id']}"}}
    if u.get("scim_external_id"):
        out["externalId"] = u["scim_external_id"]
    return out


def _display_name(body: dict[str, Any]) -> str | None:
    if body.get("displayName"):
        return str(body["displayName"])[:255]
    name = body.get("name") or {}
    if name.get("formatted"):
        return str(name["formatted"])[:255]
    joined = " ".join(x for x in (name.get("givenName"), name.get("familyName")) if x)
    return joined[:255] or None


def _email(body: dict[str, Any]) -> str:
    for e in body.get("emails") or []:
        if e.get("primary") and e.get("value"):
            return str(e["value"]).strip().lower()
    return str(body.get("userName") or "").strip().lower()


def _bool(v: Any) -> bool:
    return v if isinstance(v, bool) else str(v).strip().lower() == "true"     # Entra sends "False"


async def _audit(c: ScimCtx, action: str, uid: uuid.UUID | None, **after: Any) -> None:
    await audit(c.db, actor_id=None, actor_kind="system", action=action, entity_type="user", entity_id=uid,
                organization_id=c.org_id, after={**after, "via": "scim", "scim_token": str(c.token_id)}, ip=c.ip)


async def _set_active(c: ScimCtx, u: dict[str, Any], active: bool) -> None:
    if active and u["status"] in ("suspended", "deactivated"):
        await c.db.execute(text("UPDATE users SET status = 'active', updated_at = now() WHERE id = :u"), {"u": u["id"]})
        await _audit(c, "user.status", u["id"], status="active")
    elif not active and u["status"] in ("active", "invited"):
        await c.db.execute(text("UPDATE users SET status = 'deactivated', updated_at = now() WHERE id = :u"), {"u": u["id"]})
        await c.db.execute(text("UPDATE refresh_tokens SET revoked_at = now() WHERE user_id = :u AND revoked_at IS NULL"),
                           {"u": u["id"]})
        await _audit(c, "user.status", u["id"], status="deactivated")


async def _check_domain(c: ScimCtx, email: str) -> None:
    allowed = [d.lower().lstrip("@") for d in (c.org["settings"] or {}).get("allowed_email_domains") or []]
    if allowed and email.rsplit("@", 1)[-1] not in allowed:
        raise ScimError(400, f"E-mail domain not allowed for {c.org['name']}", "invalidValue")


# ------------------------------------------------------------ discovery

@router.get("/ServiceProviderConfig")
async def service_provider_config(c: S):
    return scim({"schemas": ["urn:ietf:params:scim:schemas:core:2.0:ServiceProviderConfig"],
                 "patch": {"supported": True}, "bulk": {"supported": False, "maxOperations": 0, "maxPayloadSize": 0},
                 "filter": {"supported": True, "maxResults": 200}, "changePassword": {"supported": False},
                 "sort": {"supported": False}, "etag": {"supported": False},
                 "authenticationSchemes": [{"type": "oauthbearertoken", "name": "Bearer token", "primary": True,
                                            "description": "Per-organisation CSLMS SCIM token"}]})


@router.get("/ResourceTypes")
async def resource_types(c: S):
    res = [{"schemas": ["urn:ietf:params:scim:schemas:core:2.0:ResourceType"], "id": n, "name": n,
            "endpoint": f"/{n}s", "schema": sch} for n, sch in (("User", USER_SCHEMA), ("Group", GROUP_SCHEMA))]
    return scim({"schemas": [LIST_SCHEMA], "totalResults": 2, "startIndex": 1, "itemsPerPage": 2, "Resources": res})


@router.get("/Schemas")
async def schemas(c: S):
    res = [{"id": USER_SCHEMA, "name": "User"}, {"id": GROUP_SCHEMA, "name": "Group"}]
    return scim({"schemas": [LIST_SCHEMA], "totalResults": 2, "startIndex": 1, "itemsPerPage": 2, "Resources": res})


# ---------------------------------------------------------------- users

_FILTER = re.compile(r'^\s*(userName|externalId|emails(?:\.value)?|emails\[type eq "work"\]\.value|displayName|id)'
                     r'\s+eq\s+"((?:[^"\\]|\\.)*)"\s*$', re.IGNORECASE)


@router.get("/Users")
async def list_users(c: S, filter: str | None = Query(default=None, max_length=500),  # noqa: A002
                     startIndex: int = Query(default=1, ge=1), count: int = Query(default=100, ge=0, le=200)):  # noqa: N803
    where, prm = "organization_id = :o AND kind <> 'service'", {"o": c.org_id}
    if filter:
        m = _FILTER.match(filter)
        if not m:
            raise ScimError(400, "Unsupported filter; use: userName|externalId|emails.value|id eq \"…\"", "invalidFilter")
        attr, val = m.group(1).lower(), m.group(2).replace('\\"', '"')
        if attr == "externalid":
            where += " AND scim_external_id = :v"
        elif attr == "id":
            try:
                prm["v"] = str(uuid.UUID(val))
            except ValueError:
                return scim({"schemas": [LIST_SCHEMA], "totalResults": 0, "startIndex": startIndex, "itemsPerPage": 0,
                             "Resources": []})
            where += " AND id = CAST(:v AS uuid)"
        elif attr == "displayname":
            where += " AND display_name = :v"
        else:
            where += " AND lower(email) = lower(:v)"
        prm.setdefault("v", val)
    total = (await c.db.execute(text(f"SELECT count(*) FROM users WHERE {where}"), prm)).scalar_one()  # noqa: S608
    rows = (await c.db.execute(text(f"SELECT * FROM users WHERE {where} ORDER BY created_at, id "  # noqa: S608
                                    "OFFSET :off LIMIT :lim"), {**prm, "off": startIndex - 1, "lim": count})).mappings()
    res = [await _user_out(c, dict(r)) for r in rows]
    return scim({"schemas": [LIST_SCHEMA], "totalResults": total, "startIndex": startIndex,
                 "itemsPerPage": len(res), "Resources": res})


@router.get("/Users/{uid}")
async def get_user(c: S, uid: str):
    return scim(await _user_out(c, await _user_row(c, uid)))


@router.post("/Users")
async def create_user(c: S, body: dict[str, Any] = Body(...)):
    email = _email(body)
    if "@" not in email or len(email) > 320:
        raise ScimError(400, "userName must be an e-mail address", "invalidValue")
    await _check_domain(c, email)
    existing = (await c.db.execute(text("SELECT organization_id FROM users WHERE lower(email) = :e"), {"e": email})).first()
    if existing:
        raise ScimError(409, "A user with this userName already exists", "uniqueness")
    uid = uuid.uuid4()
    kind = "customer" if c.org["kind"] == "customer" else "staff"
    has_sso = bool((await c.db.execute(text("SELECT 1 FROM identity_providers WHERE organization_id = :o AND is_enabled"),
                                       {"o": c.org_id})).first())
    active = _bool(body.get("active", True))
    status = ("active" if has_sso else "invited") if active else "deactivated"
    await c.db.execute(text("""INSERT INTO users (id, organization_id, email, display_name, kind, status, scim_external_id)
                               VALUES (:i, :o, :e, :n, CAST(:k AS principal_kind), CAST(:s AS user_status), :x)"""),
                       {"i": uid, "o": c.org_id, "e": email, "n": _display_name(body) or email.split("@")[0], "k": kind,
                        "s": status, "x": body.get("externalId")})
    if kind == "customer":       # a customer account always has at least the end-user role
        await c.db.execute(text("""INSERT INTO user_roles (user_id, role_code, scope_type, scope_id)
                                   VALUES (:u, 'customer_user', 'organization', :o)"""), {"u": uid, "o": c.org_id})
    await _audit(c, "user.create", uid, email=email, status=status)
    if status == "invited":
        from app.core.settings_store import section
        from app.modules.identity import tokens
        hours = int((await section(c.db, "security"))["invite_valid_hours"])
        await tokens.issue(c.db, user_id=uid, organization_id=c.org_id, purpose="invite",
                           valid_for=dt.timedelta(hours=hours), created_by=None)
    out = await _user_out(c, await _user_row(c, str(uid)))
    return scim(out, 201, {"Location": out["meta"]["location"]})


async def _apply(c: ScimCtx, u: dict[str, Any], attrs: dict[str, Any]) -> None:
    sets, prm = [], {"u": u["id"]}
    if "displayName" in attrs or "name" in attrs:
        name = _display_name(attrs)
        if name:
            sets.append("display_name = :n")
            prm["n"] = name
    if "externalId" in attrs:
        sets.append("scim_external_id = :x")
        prm["x"] = attrs["externalId"]
    new_email = _email(attrs) if ("userName" in attrs or "emails" in attrs) else None
    if new_email and new_email != u["email"].lower():
        await _check_domain(c, new_email)
        if (await c.db.execute(text("SELECT 1 FROM users WHERE lower(email) = :e AND id <> :u"),
                               {"e": new_email, "u": u["id"]})).first():
            raise ScimError(409, "A user with this userName already exists", "uniqueness")
        sets.append("email = :e")
        prm["e"] = new_email
    if sets:
        await c.db.execute(text(f"UPDATE users SET {', '.join(sets)}, updated_at = now() WHERE id = :u"), prm)  # noqa: S608
        await _audit(c, "user.update", u["id"], fields=sorted(k for k in attrs if k != "schemas"))
    if "active" in attrs:
        await _set_active(c, u, _bool(attrs["active"]))


@router.put("/Users/{uid}")
async def replace_user(c: S, uid: str, body: dict[str, Any] = Body(...)):
    u = await _user_row(c, uid)
    await _apply(c, u, {k: v for k, v in body.items() if k in ("userName", "emails", "displayName", "name",
                                                               "externalId", "active")})
    return scim(await _user_out(c, await _user_row(c, uid)))


# CSLMS keeps one display name, so the separate name.givenName / name.familyName paths are ignored:
# directories always send displayName (or name.formatted) alongside them.
_PATH_MAP = {"active": "active", "displayname": "displayName", "externalid": "externalId", "username": "userName",
             "name.formatted": "name", 'emails[type eq "work"].value': "emails"}


@router.patch("/Users/{uid}")
async def patch_user(c: S, uid: str, body: dict[str, Any] = Body(...)):
    u = await _user_row(c, uid)
    for op in body.get("Operations") or []:
        kind = str(op.get("op", "")).lower()
        if kind not in ("replace", "add"):
            raise ScimError(400, f"Unsupported operation {op.get('op')!r} on User", "invalidSyntax")
        path, value = op.get("path"), op.get("value")
        if path is None:
            attrs = dict(value or {})
        else:
            key = _PATH_MAP.get(str(path).lower())
            if key is None:
                continue                                  # ignore attributes CSLMS does not store
            if key == "name":
                attrs = {"name": {"formatted": value}}
            elif key == "emails":
                attrs = {"emails": [{"value": value, "primary": True}]}
            else:
                attrs = {key: value}
        await _apply(c, u, attrs)
        u = await _user_row(c, uid)
    return scim(await _user_out(c, u))


@router.delete("/Users/{uid}", status_code=204, response_model=None)
async def delete_user(c: S, uid: str) -> Response:
    await _set_active(c, await _user_row(c, uid), False)     # deactivate, never delete
    return Response(status_code=204)


# --------------------------------------------------------------- groups

async def _group_out(c: ScimCtx, code: str, with_members: bool = True) -> dict[str, Any]:
    out: dict[str, Any] = {"schemas": [GROUP_SCHEMA], "id": code, "displayName": role_groups(c.org["kind"])[code],
                           "meta": {"resourceType": "Group", "location": f"{c.base}/Groups/{code}"}}
    if with_members:
        rows = (await c.db.execute(text("""SELECT u.id, u.email FROM user_roles r JOIN users u ON u.id = r.user_id
            WHERE r.role_code = :r AND u.organization_id = :o ORDER BY u.email"""), {"r": code, "o": c.org_id})).mappings()
        out["members"] = [{"value": str(m["id"]), "display": m["email"]} for m in rows]
    return out


def _group_code(c: ScimCtx, gid: str) -> str:
    if gid not in role_groups(c.org["kind"]):
        raise ScimError(404, "Group not found")
    return gid


@router.get("/Groups")
async def list_groups(c: S, filter: str | None = Query(default=None, max_length=500),  # noqa: A002
                      excludedAttributes: str | None = None):  # noqa: N803
    groups = role_groups(c.org["kind"])
    codes = list(groups)
    if filter:
        m = _FILTER.match(filter)
        if not m or m.group(1).lower() not in ("displayname", "id"):
            raise ScimError(400, "Unsupported filter; use displayName eq \"…\"", "invalidFilter")
        codes = [k for k, v in groups.items() if m.group(2) in (v, k)]
    members = not (excludedAttributes and "members" in excludedAttributes)
    res = [await _group_out(c, k, members) for k in codes]
    return scim({"schemas": [LIST_SCHEMA], "totalResults": len(res), "startIndex": 1, "itemsPerPage": len(res),
                 "Resources": res})


@router.get("/Groups/{gid}")
async def get_group(c: S, gid: str):
    return scim(await _group_out(c, _group_code(c, gid)))


@router.post("/Groups")
async def create_group(c: S, body: dict[str, Any] = Body(...)):
    """Groups are fixed (one per role). A directory 'creating' a group whose name matches a role gets that role."""
    name = str(body.get("displayName", ""))
    code = next((k for k, v in role_groups(c.org["kind"]).items() if v.lower() == name.lower() or k == name), None)
    if code is None:
        raise ScimError(400, "Groups are CSLMS roles; use one of: " + ", ".join(role_groups(c.org["kind"]).values()),
                        "invalidValue")
    for m in body.get("members") or []:
        await _add_member(c, code, str(m.get("value")))
    return scim(await _group_out(c, code), 201)


async def _add_member(c: ScimCtx, code: str, uid: str) -> None:
    u = await _user_row(c, uid)
    st, sid = _grant_scope(c)
    exists = (await c.db.execute(text("""SELECT 1 FROM user_roles WHERE user_id = :u AND role_code = :r"""),
                                 {"u": u["id"], "r": code})).first()
    if not exists:
        await c.db.execute(text("""INSERT INTO user_roles (user_id, role_code, scope_type, scope_id)
                                   VALUES (:u, :r, CAST(:st AS scope_type), :sid)"""),
                           {"u": u["id"], "r": code, "st": st, "sid": sid})
        await _audit(c, "role.grant", u["id"], role=code)


async def _remove_member(c: ScimCtx, code: str, uid: str) -> None:
    u = await _user_row(c, uid)
    res = await c.db.execute(text("DELETE FROM user_roles WHERE user_id = :u AND role_code = :r RETURNING 1"),
                             {"u": u["id"], "r": code})
    if res.first():
        await _audit(c, "role.revoke", u["id"], role=code)


_MEMBER_PATH = re.compile(r'^members\[value eq "([^"]+)"\]$', re.IGNORECASE)


@router.patch("/Groups/{gid}")
async def patch_group(c: S, gid: str, body: dict[str, Any] = Body(...)):
    code = _group_code(c, gid)
    for op in body.get("Operations") or []:
        kind, path, value = str(op.get("op", "")).lower(), op.get("path"), op.get("value")
        if kind == "add" and (path or "").lower() in ("members", ""):
            for m in value or []:
                await _add_member(c, code, str(m.get("value")))
        elif kind == "remove" and path and _MEMBER_PATH.match(path):
            await _remove_member(c, code, _MEMBER_PATH.match(path).group(1))   # type: ignore[union-attr]
        elif kind == "remove" and (path or "").lower() == "members":
            for m in value or []:
                await _remove_member(c, code, str(m.get("value")))
        elif kind == "replace" and (path or "").lower() == "members":
            await _replace_members(c, code, [str(m.get("value")) for m in value or []])
        elif kind == "replace" and (path or "").lower() == "displayname":
            continue                                       # role names are fixed
        else:
            raise ScimError(400, f"Unsupported operation on Group: {op.get('op')} {path}", "invalidSyntax")
    return Response(status_code=204)


async def _replace_members(c: ScimCtx, code: str, wanted: list[str]) -> None:
    current = {str(r) for r in (await c.db.execute(text("""SELECT r.user_id FROM user_roles r JOIN users u ON u.id = r.user_id
        WHERE r.role_code = :r AND u.organization_id = :o"""), {"r": code, "o": c.org_id})).scalars()}
    for uid in set(wanted) - current:
        await _add_member(c, code, uid)
    for uid in current - set(wanted):
        await _remove_member(c, code, uid)


@router.put("/Groups/{gid}")
async def replace_group(c: S, gid: str, body: dict[str, Any] = Body(...)):
    code = _group_code(c, gid)
    await _replace_members(c, code, [str(m.get("value")) for m in body.get("members") or []])
    return scim(await _group_out(c, code))


# ------------------------------------------------------------ admin API

class TokenIn(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: str = Field(min_length=3, max_length=100)
    expires_days: int = Field(default=365, ge=1, le=730)


async def _org_admin(ctx: Ctx, org_id: uuid.UUID) -> dict[str, Any]:
    p = ctx.principal
    from app.core.db import elevated
    async with elevated(ctx.db):
        org = (await ctx.db.execute(text("SELECT id, name, kind::text AS kind FROM organizations WHERE id = :o"),
                                    {"o": org_id})).mappings().first()
    if org is None:
        raise NotFound()
    if p.is_staff:
        p.require("admin.config" if org["kind"] == "internal" else "org.manage")
    elif not (p.organization_id == org_id and p.has("user.invite", org_id=org_id)):
        raise NotFound()                                    # customer admins: own organisation only
    return dict(org)


@admin_router.get("/organizations/{org_id}/scim-tokens", summary="SCIM provisioning tokens and endpoint")
async def list_tokens(ctx: Ctx, org_id: uuid.UUID):
    await _org_admin(ctx, org_id)
    rows = (await ctx.db.execute(text("""SELECT id, name, prefix, created_at, expires_at, last_used_at,
        revoked_at IS NOT NULL AS revoked FROM scim_tokens WHERE organization_id = :o ORDER BY created_at DESC"""),
        {"o": org_id})).mappings()
    return {"base_url": get_settings().portal_base_url.rstrip("/") + "/scim/v2", "tokens": [dict(r) for r in rows]}


@admin_router.post("/organizations/{org_id}/scim-tokens", status_code=201, summary="Create a SCIM token (shown once)")
async def create_token(ctx: Ctx, org_id: uuid.UUID, body: TokenIn):
    await _org_admin(ctx, org_id)
    prefix = secrets.token_hex(4)
    token = f"{SCIM_PREFIX}{prefix}_{secrets.token_urlsafe(36)}"
    tid = uuid.uuid4()
    expires = utcnow() + dt.timedelta(days=body.expires_days)
    await ctx.db.execute(text("""INSERT INTO scim_tokens (id, organization_id, name, prefix, token_hash, created_by, expires_at)
                                 VALUES (:i, :o, :n, :p, :h, :by, :e)"""),
                         {"i": tid, "o": org_id, "n": body.name, "p": f"scim_{prefix}", "h": sha256_hex(token),
                          "by": ctx.principal.user_id, "e": expires})
    await audit(ctx.db, actor_id=ctx.principal.user_id, actor_kind=ctx.principal.kind, action="scim_token.create",
                entity_type="organization", entity_id=org_id, organization_id=org_id,
                after={"name": body.name, "expires_at": expires.isoformat()}, ip=ctx.ip)
    return {"id": tid, "token": token, "expires_at": expires,
            "base_url": get_settings().portal_base_url.rstrip("/") + "/scim/v2",
            "note": "Store this token in your directory now; it cannot be shown again."}


@admin_router.delete("/organizations/{org_id}/scim-tokens/{token_id}", status_code=204, response_model=None)
async def revoke_token(ctx: Ctx, org_id: uuid.UUID, token_id: uuid.UUID) -> None:
    await _org_admin(ctx, org_id)
    res = await ctx.db.execute(text("""UPDATE scim_tokens SET revoked_at = now() WHERE id = :t AND organization_id = :o
                                       AND revoked_at IS NULL RETURNING id"""), {"t": token_id, "o": org_id})
    if res.first() is None:
        raise NotFound()
    await audit(ctx.db, actor_id=ctx.principal.user_id, actor_kind=ctx.principal.kind, action="scim_token.revoke",
                entity_type="organization", entity_id=org_id, organization_id=org_id, after={"token": str(token_id)},
                ip=ctx.ip)

