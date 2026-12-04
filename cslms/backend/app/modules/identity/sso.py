"""Phase 8.1 — single sign-on with OpenID Connect (authorization code flow + PKCE).

Trust model
-----------
* The identity provider (IdP) proves *who* someone is; CSLMS still decides *what* they may do.
  By default SSO signs in only accounts that already exist in the IdP's organisation (invited or
  active). Just-in-time creation is opt-in and only ever creates customer end-users.
* Every protocol check is enforced: exact issuer, audience/azp, expiry, nonce, PKCE (S256),
  single-use state (stored hashed, 10-minute life), asymmetric signatures only (no HS*/none),
  verified e-mail (unless the admin marks the IdP as trusted for e-mail, e.g. Entra ID).
* Outbound calls to the IdP are https-only and refuse private/loopback addresses (SSRF), except
  with the development-only ``sso_allow_insecure_issuers`` switch, which production refuses.
* Sessions created by SSO are the same rotating refresh-token sessions as password sign-in.
"""

from __future__ import annotations

import base64
import datetime as dt
import hashlib
import ipaddress
import secrets
import socket
import time
import uuid
from typing import Any, Literal
from urllib.parse import urlencode, urlsplit

import httpx
import jwt
from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import func, select, text

from app.core.audit import audit
from app.core.config import get_settings
from app.core.db import SYSTEM_CONTEXT, bind_context
from app.core.errors import NotFound, Unprocessable
from app.core.principal import Ctx, utcnow
from app.core.ratelimit import limiter
from app.core.security import decrypt_secret, encrypt_secret, sha256_hex
from app.models import Organization, OrgKind, User, UserStatus
from app.modules.identity.router import _issue, _set_cookie, _SystemSession

router = APIRouter(prefix="/api/v1/auth/sso", tags=["auth"])
admin_router = APIRouter(prefix="/api/v1", tags=["admin"])

STATE_TTL = dt.timedelta(minutes=10)
CACHE_TTL = 600.0
ALLOWED_ALGS = ["RS256", "RS384", "RS512", "PS256", "PS384", "PS512", "ES256", "ES384", "ES512"]

# Tests (and only tests) inject an httpx MockTransport here.
transport: httpx.AsyncBaseTransport | None = None
_cache: dict[str, tuple[float, dict[str, Any]]] = {}


class SsoError(Exception):
    """Ends the browser flow with ?sso_error=<code> on the login page."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


# ------------------------------------------------------------------ IdP I/O

def check_idp_url(url: str) -> None:
    parts = urlsplit(url)
    insecure = get_settings().sso_allow_insecure_issuers
    if not parts.hostname or parts.scheme not in (("https", "http") if insecure else ("https",)):
        raise Unprocessable("Identity provider URLs must use https")
    if insecure:
        return
    for info in socket.getaddrinfo(parts.hostname, parts.port or 443, proto=socket.IPPROTO_TCP):
        ip = ipaddress.ip_address(info[4][0])
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_multicast or ip.is_reserved or ip.is_unspecified:
            raise Unprocessable("Identity provider resolves to a non-public address")


def _client() -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=transport, timeout=get_settings().sso_http_timeout_seconds,
                             follow_redirects=False, headers={"User-Agent": "CSLMS-SSO/1.0"})


async def _get_json(url: str, *, cache: bool = True, force: bool = False) -> dict[str, Any]:
    hit = _cache.get(url)
    if cache and hit and not force and hit[0] > time.monotonic():
        return hit[1]
    check_idp_url(url)
    async with _client() as c:
        r = await c.get(url)
    if r.status_code != 200:
        raise SsoError("idp_unreachable")
    doc = r.json()
    _cache[url] = (time.monotonic() + CACHE_TTL, doc)
    return doc


def _norm(issuer: str) -> str:
    return issuer.rstrip("/")


async def discovery(issuer: str) -> dict[str, Any]:
    doc = await _get_json(_norm(issuer) + "/.well-known/openid-configuration")
    if _norm(str(doc.get("issuer", ""))) != _norm(issuer):
        raise SsoError("issuer_mismatch")
    for k in ("authorization_endpoint", "token_endpoint", "jwks_uri"):
        if not doc.get(k):
            raise SsoError("idp_misconfigured")
    return doc


def pkce_pair() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    return verifier, challenge


async def _signing_key(jwks_uri: str, kid: str | None, alg: str) -> Any:
    for attempt in (False, True):            # refresh once on an unknown key id (key rotation)
        keys = (await _get_json(jwks_uri, force=attempt)).get("keys", [])
        for k in keys:
            if (kid is None or k.get("kid") == kid) and k.get("use", "sig") == "sig":
                return jwt.PyJWK(k, algorithm=alg).key
    raise SsoError("invalid_token")


async def validate_id_token(id_token: str, *, issuer: str, client_id: str, nonce: str, jwks_uri: str) -> dict[str, Any]:
    try:
        header = jwt.get_unverified_header(id_token)
    except jwt.PyJWTError:
        raise SsoError("invalid_token") from None
    alg = header.get("alg", "")
    if alg not in ALLOWED_ALGS:
        raise SsoError("invalid_token")
    key = await _signing_key(jwks_uri, header.get("kid"), alg)
    try:
        claims = jwt.decode(id_token, key=key, algorithms=[alg], audience=client_id, issuer=None, leeway=60,
                            options={"require": ["iss", "sub", "aud", "exp", "iat"]})
    except jwt.PyJWTError:
        raise SsoError("invalid_token") from None
    if _norm(str(claims["iss"])) != _norm(issuer):
        raise SsoError("invalid_token")
    aud = claims["aud"] if isinstance(claims["aud"], list) else [claims["aud"]]
    if len(aud) > 1 and claims.get("azp") != client_id:
        raise SsoError("invalid_token")
    if not secrets.compare_digest(str(claims.get("nonce", "")), nonce):
        raise SsoError("invalid_token")
    return claims


# ------------------------------------------------------------- persistence

async def _idp_for_email(db, email: str) -> dict[str, Any] | None:
    domain = email.rsplit("@", 1)[-1].strip().lower() if "@" in email else ""
    if not domain:
        return None
    return (await db.execute(text("""
        SELECT i.*, o.kind::text AS org_kind, o.is_active AS org_active FROM identity_providers i
          JOIN organizations o ON o.id = i.organization_id
         WHERE i.is_enabled AND :d = ANY(i.email_domains) LIMIT 1"""), {"d": domain})).mappings().first()


def _login_url(app: str, error: str | None = None) -> str:
    return f"/{app}/" + (f"?sso_error={error}" if error else "")


# ----------------------------------------------------------- public routes

class DiscoverIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    email: str = Field(min_length=3, max_length=320)


@router.post("/discover", summary="Does this e-mail domain sign in with SSO? (depends on the domain only)",
             dependencies=[Depends(limiter("sso", "login_rate_per_minute"))])
async def discover(body: DiscoverIn) -> dict:
    async with _SystemSession() as db:
        idp = await _idp_for_email(db, body.email)
    if not idp or not idp["org_active"]:
        return {"sso": False}
    return {"sso": True, "provider": idp["display_name"], "required": idp["enforce_sso"]}


@router.get("/start", summary="Begin SSO: redirects the browser to the identity provider",
            dependencies=[Depends(limiter("sso", "login_rate_per_minute"))])
async def start(email: str = Query(min_length=3, max_length=320), app: Literal["portal", "workspace"] = "portal"):
    async with _SystemSession() as db:
        idp = await _idp_for_email(db, email)
        if not idp or not idp["org_active"]:
            return RedirectResponse(_login_url(app, "not_configured"), status_code=302)
        if idp["kind"] == "saml":
            from app.modules.identity.saml import authn_redirect
            relay = secrets.token_urlsafe(32)
            url, request_id = authn_redirect(dict(idp), relay)
            await db.execute(text("DELETE FROM sso_login_states WHERE created_at < :cut"), {"cut": utcnow() - STATE_TTL})
            await db.execute(text("""INSERT INTO sso_login_states (state_hash, idp_id, nonce, code_verifier_enc, app, login_hint)
                                     VALUES (:h, :i, :n, '-', :a, :e)"""),
                             {"h": sha256_hex(relay), "i": idp["id"], "n": request_id, "a": app, "e": email.strip().lower()})
            await db.commit()
            return RedirectResponse(url, status_code=302)
        try:
            doc = await discovery(idp["issuer"])
        except (SsoError, httpx.HTTPError, Unprocessable, ValueError):
            return RedirectResponse(_login_url(app, "idp_unreachable"), status_code=302)
        state, nonce = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
        verifier, challenge = pkce_pair()
        await db.execute(text("DELETE FROM sso_login_states WHERE created_at < :cut"), {"cut": utcnow() - STATE_TTL})
        await db.execute(text("""INSERT INTO sso_login_states (state_hash, idp_id, nonce, code_verifier_enc, app, login_hint)
                                 VALUES (:h, :i, :n, :v, :a, :e)"""),
                         {"h": sha256_hex(state), "i": idp["id"], "n": nonce, "v": encrypt_secret(verifier),
                          "a": app, "e": email.strip().lower()})
        await db.commit()
    q = urlencode({"response_type": "code", "client_id": idp["client_id"], "redirect_uri": redirect_uri(),
                   "scope": idp["scopes"], "state": state, "nonce": nonce, "code_challenge": challenge,
                   "code_challenge_method": "S256", "login_hint": email.strip()})
    sep = "&" if "?" in doc["authorization_endpoint"] else "?"
    return RedirectResponse(f"{doc['authorization_endpoint']}{sep}{q}", status_code=302)


def redirect_uri() -> str:
    return get_settings().portal_base_url.rstrip("/") + "/api/v1/auth/sso/callback"


@router.get("/callback", summary="Identity provider returns here; creates the CSLMS session",
            dependencies=[Depends(limiter("sso", "login_rate_per_minute"))])
async def callback(request: Request, state: str = Query(default="", max_length=200),
                   code: str | None = Query(default=None, max_length=4000),
                   error: str | None = Query(default=None, max_length=200)):
    ip = request.client.host if request.client else None
    async with _SystemSession() as db:
        row = (await db.execute(text("""DELETE FROM sso_login_states WHERE state_hash = :h
                                        RETURNING idp_id, nonce, code_verifier_enc, app, created_at"""),
                                {"h": sha256_hex(state)})).mappings().first() if state else None
        await db.commit()                                           # single use, even if the rest fails
        await bind_context(db, SYSTEM_CONTEXT)                      # context is transaction-local
        if row is None:
            return RedirectResponse(_login_url("portal", "expired"), status_code=302)
        app = row["app"]
        if utcnow() - row["created_at"] > STATE_TTL:
            return RedirectResponse(_login_url(app, "expired"), status_code=302)
        idp = (await db.execute(text("SELECT * FROM identity_providers WHERE id = :i AND is_enabled AND kind = 'oidc'"),
                                {"i": row["idp_id"]})).mappings().first()
        try:
            if idp is None:
                raise SsoError("not_configured")
            if error or not code:
                raise SsoError("idp_error")
            claims = await _exchange_and_validate(idp, code, row)
            user = await _resolve_user(db, idp, claims, ip)
            tokens = await _issue(db, user, uuid.uuid4(), request)
            user.last_login_at, user.failed_logins, user.locked_until = utcnow(), 0, None
            await audit(db, actor_id=user.id, actor_kind=user.kind.value, action="auth.sso_login", entity_type="user",
                        entity_id=user.id, organization_id=user.organization_id,
                        after={"idp": str(idp["id"]), "subject": claims["sub"]}, ip=ip)
            await db.commit()
        except SsoError as e:
            await db.rollback()
            await bind_context(db, SYSTEM_CONTEXT)
            await audit(db, actor_id=None, actor_kind="system", action="auth.sso_failed", entity_type="identity_provider",
                        entity_id=idp["id"] if idp else None, organization_id=idp["organization_id"] if idp else None,
                        after={"reason": e.code}, ip=ip)
            await db.commit()
            return RedirectResponse(_login_url(app, e.code), status_code=302)
    resp = RedirectResponse(_login_url(app), status_code=302)
    _set_cookie(resp, tokens.refresh_token or "")
    return resp


async def _exchange_and_validate(idp: dict[str, Any], code: str, row: dict[str, Any]) -> dict[str, Any]:
    try:
        doc = await discovery(idp["issuer"])
        check_idp_url(doc["token_endpoint"])
        secret = decrypt_secret(idp["client_secret_enc"]) or ""
        async with _client() as c:
            r = await c.post(doc["token_endpoint"], data={
                "grant_type": "authorization_code", "code": code, "redirect_uri": redirect_uri(),
                "client_id": idp["client_id"], "client_secret": secret,
                "code_verifier": decrypt_secret(row["code_verifier_enc"]) or ""},
                headers={"Accept": "application/json"})
        if r.status_code != 200 or not r.json().get("id_token"):
            raise SsoError("idp_error")
        return await validate_id_token(r.json()["id_token"], issuer=idp["issuer"], client_id=idp["client_id"],
                                       nonce=row["nonce"], jwks_uri=doc["jwks_uri"])
    except (httpx.HTTPError, ValueError, Unprocessable):
        raise SsoError("idp_unreachable") from None


async def _resolve_user(db, idp: dict[str, Any], claims: dict[str, Any], ip: str | None) -> User:
    org = (await db.execute(select(Organization).where(Organization.id == idp["organization_id"]))).scalar_one()
    if not org.is_active:
        raise SsoError("suspended")
    sub = str(claims["sub"])[:255]
    user = (await db.execute(select(User).where(User.external_idp_id == idp["id"], User.external_subject == sub)
                             .with_for_update())).scalar_one_or_none()
    if user is None:
        email = str(claims.get("email") or claims.get("preferred_username") or "").strip().lower()
        verified = claims.get("email_verified") is True or idp["trust_email"]
        if "@" not in email or not verified:
            raise SsoError("email_unverified")
        if idp["email_domains"] and email.rsplit("@", 1)[1] not in idp["email_domains"]:
            raise SsoError("domain")
        user = (await db.execute(select(User).where(func.lower(User.email) == email,
                                                    User.organization_id == org.id).with_for_update())).scalar_one_or_none()
        if user is None:
            if not (idp["jit_provisioning"] and org.kind == OrgKind.customer):
                raise SsoError("no_account")
            user = await _jit_create(db, org, email, str(claims.get("name") or email.split("@")[0])[:200], ip)
        if user.external_subject and (user.external_idp_id, user.external_subject) != (idp["id"], sub):
            raise SsoError("no_account")             # already linked to a different identity
        user.external_idp_id, user.external_subject = idp["id"], sub
        await audit(db, actor_id=user.id, actor_kind="system", action="auth.sso_linked", entity_type="user",
                    entity_id=user.id, organization_id=org.id, after={"idp": str(idp["id"]), "subject": sub}, ip=ip)
    if user.organization_id != org.id:
        raise SsoError("no_account")
    if user.status == UserStatus.invited:
        user.status = UserStatus.active
        await db.execute(text("UPDATE user_tokens SET used_at = now() WHERE user_id = :u AND used_at IS NULL"),
                         {"u": user.id})
        await audit(db, actor_id=user.id, actor_kind="system", action="auth.invite_accepted", entity_type="user",
                    entity_id=user.id, organization_id=org.id, after={"via": "sso"}, ip=ip)
    if user.status != UserStatus.active:
        raise SsoError("suspended")
    return user


async def _jit_create(db, org: Organization, email: str, name: str, ip: str | None) -> User:
    uid = uuid.uuid4()
    await db.execute(text("""INSERT INTO users (id, organization_id, email, display_name, kind, status)
                             VALUES (:i, :o, :e, :n, 'customer', 'active')"""),
                     {"i": uid, "o": org.id, "e": email, "n": name})
    await db.execute(text("""INSERT INTO user_roles (user_id, role_code, scope_type, scope_id)
                             VALUES (:u, 'customer_user', 'organization', :o)"""), {"u": uid, "o": org.id})
    await audit(db, actor_id=uid, actor_kind="system", action="user.create", entity_type="user", entity_id=uid,
                organization_id=org.id, after={"email": email, "via": "sso_jit", "role": "customer_user"}, ip=ip)
    return (await db.execute(select(User).where(User.id == uid))).scalar_one()


# ------------------------------------------------------------ admin routes

class IdpIn(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    kind: Literal["oidc", "saml"] = "oidc"
    display_name: str = Field(min_length=2, max_length=100)
    issuer: str | None = Field(default=None, min_length=8, max_length=500)            # OIDC
    client_id: str | None = Field(default=None, min_length=1, max_length=255)         # OIDC
    saml_entity_id: str | None = Field(default=None, min_length=3, max_length=500)    # SAML
    saml_sso_url: str | None = Field(default=None, min_length=8, max_length=500)      # SAML
    saml_certificate: str | None = Field(default=None, max_length=20000)              # SAML (PEM)
    client_secret: str | None = Field(default=None, max_length=2000)   # omit to keep the stored one
    scopes: str = Field(default="openid email profile", max_length=255)
    email_domains: list[str] = Field(default_factory=list, max_length=20)
    trust_email: bool = False
    enforce_sso: bool = False
    jit_provisioning: bool = False
    is_enabled: bool = True

    @field_validator("email_domains")
    @classmethod
    def _domains(cls, v: list[str]) -> list[str]:
        out = []
        for d in v:
            d = d.strip().lower().lstrip("@")
            if not d or "." not in d or " " in d:
                raise ValueError(f"Invalid domain {d!r}")
            out.append(d)
        return sorted(set(out))

    @field_validator("scopes")
    @classmethod
    def _scopes(cls, v: str) -> str:
        if "openid" not in v.split():
            raise ValueError("Scopes must include 'openid'")
        return v

    @field_validator("saml_certificate")
    @classmethod
    def _cert(cls, v: str | None) -> str | None:
        if not v:
            return v
        from cryptography import x509
        pem = v.strip()
        if "BEGIN CERTIFICATE" not in pem:                       # accept the bare base64 IdPs often show
            pem = "-----BEGIN CERTIFICATE-----\n" + "\n".join(pem.split()) + "\n-----END CERTIFICATE-----"
        try:
            x509.load_pem_x509_certificate(pem.encode())
        except ValueError:
            raise ValueError("Not a valid X.509 certificate") from None
        return pem


def _can_configure(ctx: Ctx, org: Organization) -> None:
    p = ctx.principal
    if not p.is_staff:
        raise NotFound()
    p.require("admin.config" if org.kind == OrgKind.internal else "org.manage")


def _out(r: dict[str, Any] | None) -> dict[str, Any] | None:
    if r is None:
        return None
    out = {k: r[k] for k in ("id", "kind", "display_name", "issuer", "client_id", "scopes", "email_domains",
                             "trust_email", "enforce_sso", "jit_provisioning", "is_enabled", "updated_at",
                             "saml_entity_id", "saml_sso_url")}
    return out | {"has_secret": bool(r["client_secret_enc"]), "has_certificate": bool(r["saml_certificate"]),
                  "redirect_uri": redirect_uri()}


async def _org(ctx: Ctx, org_id: uuid.UUID) -> Organization:
    org = (await ctx.db.execute(select(Organization).where(Organization.id == org_id))).scalar_one_or_none()
    if org is None:
        raise NotFound()
    _can_configure(ctx, org)
    return org


@admin_router.get("/organizations/{org_id}/identity-provider", summary="SSO configuration of an organisation")
async def get_idp(ctx: Ctx, org_id: uuid.UUID):
    await _org(ctx, org_id)
    row = (await ctx.db.execute(text("SELECT * FROM identity_providers WHERE organization_id = :o"),
                                {"o": org_id})).mappings().first()
    from app.modules.identity.saml import acs_url, sp_entity_id
    return {"identity_provider": _out(row), "redirect_uri": redirect_uri(),
            "saml": {"sp_entity_id": sp_entity_id(), "acs_url": acs_url(), "metadata_url": sp_entity_id()}}


@admin_router.put("/organizations/{org_id}/identity-provider", summary="Create or update SSO for an organisation")
async def put_idp(ctx: Ctx, org_id: uuid.UUID, body: IdpIn):
    org = await _org(ctx, org_id)
    if body.kind == "oidc":
        if not (body.issuer and body.client_id):
            raise Unprocessable("OpenID Connect needs the issuer URL and client ID")
        check_idp_url(body.issuer)
    else:
        if not (body.saml_entity_id and body.saml_sso_url):
            raise Unprocessable("SAML needs the identity provider's entity ID and single sign-on URL")
        check_idp_url(body.saml_sso_url)
    if body.jit_provisioning and org.kind != OrgKind.customer:
        raise Unprocessable("Just-in-time creation is only available for customer organisations")
    taken = (await ctx.db.execute(text("""SELECT o.name FROM identity_providers i JOIN organizations o ON o.id = i.organization_id
        WHERE i.organization_id <> :o AND i.email_domains && CAST(:d AS text[]) LIMIT 1"""),
        {"o": org_id, "d": body.email_domains})).scalar_one_or_none()
    if taken:
        raise Unprocessable(f"One of these e-mail domains already signs in through {taken}'s identity provider")
    if body.enforce_sso:
        if org.kind == OrgKind.internal and ctx.principal.organization_id == org.id \
                and not (ctx.principal.email or "").lower().endswith(tuple("@" + d for d in body.email_domains)):
            raise Unprocessable("Enforcing SSO for staff would lock you out: your own e-mail domain is not in the list")
        if not body.email_domains:
            raise Unprocessable("List the e-mail domains before enforcing SSO")
    existing = (await ctx.db.execute(text("""SELECT id, kind, client_secret_enc, saml_certificate FROM identity_providers
                                             WHERE organization_id = :o"""), {"o": org_id})).mappings().first()
    same_kind = existing is not None and existing["kind"] == body.kind
    if body.kind == "oidc":
        if not body.client_secret and not (same_kind and existing["client_secret_enc"]):  # type: ignore[index]
            raise Unprocessable("A client secret is required")
        secret_enc = encrypt_secret(body.client_secret) if body.client_secret else existing["client_secret_enc"]  # type: ignore[index]
        cert = None
    else:
        if not body.saml_certificate and not (same_kind and existing["saml_certificate"]):  # type: ignore[index]
            raise Unprocessable("The identity provider's signing certificate is required")
        cert = body.saml_certificate or existing["saml_certificate"]  # type: ignore[index]
        secret_enc = None
    vals = {"o": org_id, "k": body.kind, "dn": body.display_name, "iss": _norm(body.issuer) if body.kind == "oidc" else None,
            "cid": body.client_id if body.kind == "oidc" else None, "sec": secret_enc, "sc": body.scopes,
            "dom": body.email_domains, "te": body.trust_email, "es": body.enforce_sso, "jit": body.jit_provisioning,
            "en": body.is_enabled, "by": ctx.principal.user_id,
            "sei": body.saml_entity_id if body.kind == "saml" else None,
            "ssu": body.saml_sso_url if body.kind == "saml" else None, "cert": cert}
    await ctx.db.execute(text("""
        INSERT INTO identity_providers (organization_id, kind, display_name, issuer, client_id, client_secret_enc, scopes,
                                        email_domains, trust_email, enforce_sso, jit_provisioning, is_enabled, created_by,
                                        saml_entity_id, saml_sso_url, saml_certificate)
        VALUES (:o, :k, :dn, :iss, :cid, :sec, :sc, :dom, :te, :es, :jit, :en, :by, :sei, :ssu, :cert)
        ON CONFLICT (organization_id) DO UPDATE SET kind = :k, display_name = :dn, issuer = :iss, client_id = :cid,
            client_secret_enc = :sec, scopes = :sc, email_domains = :dom, trust_email = :te, enforce_sso = :es,
            jit_provisioning = :jit, is_enabled = :en, saml_entity_id = :sei, saml_sso_url = :ssu,
            saml_certificate = :cert, updated_at = clock_timestamp()"""), vals)
    await audit(ctx.db, actor_id=ctx.principal.user_id, actor_kind="staff", action="sso.configure",
                entity_type="organization", entity_id=org_id, organization_id=org_id,
                after={**{k: v for k, v in body.model_dump().items() if k not in ("client_secret", "saml_certificate")},
                       "secret_changed": bool(body.client_secret)}, ip=ctx.ip)
    if body.enforce_sso:
        # Password sessions of this org end now; people sign in again through the IdP.
        await ctx.db.execute(text("""UPDATE refresh_tokens SET revoked_at = now() WHERE revoked_at IS NULL
            AND user_id IN (SELECT id FROM users WHERE organization_id = :o AND id <> :me)"""),
            {"o": org_id, "me": ctx.principal.user_id})
    return await get_idp(ctx, org_id)


@admin_router.post("/organizations/{org_id}/identity-provider/test", summary="Check the IdP's discovery document")
async def test_idp(ctx: Ctx, org_id: uuid.UUID):
    await _org(ctx, org_id)
    row = (await ctx.db.execute(text("SELECT kind, issuer, saml_certificate FROM identity_providers WHERE organization_id = :o"),
                                {"o": org_id})).mappings().first()
    if row is None:
        raise NotFound()
    if row["kind"] == "saml":
        from cryptography import x509
        cert = x509.load_pem_x509_certificate(row["saml_certificate"].encode())
        days = (cert.not_valid_after_utc - utcnow()).days
        return {"ok": days > 0, "signing_keys": 1, "certificate_expires_in_days": days,
                "problem": None if days > 0 else "signing certificate has expired"}
    try:
        doc = await discovery(row["issuer"])
        keys = (await _get_json(doc["jwks_uri"], force=True)).get("keys", [])
    except SsoError as e:
        return {"ok": False, "problem": e.code}
    except (httpx.HTTPError, ValueError, Unprocessable) as e:
        return {"ok": False, "problem": str(e) or "unreachable"}
    return {"ok": bool(keys), "authorization_endpoint": doc["authorization_endpoint"], "signing_keys": len(keys),
            "problem": None if keys else "no signing keys published"}


@admin_router.delete("/organizations/{org_id}/identity-provider", status_code=204, response_model=None)
async def delete_idp(ctx: Ctx, org_id: uuid.UUID) -> None:
    await _org(ctx, org_id)
    res = await ctx.db.execute(text("DELETE FROM identity_providers WHERE organization_id = :o RETURNING id"),
                               {"o": org_id})
    if res.first() is None:
        raise NotFound()
    await audit(ctx.db, actor_id=ctx.principal.user_id, actor_kind="staff", action="sso.remove",
                entity_type="organization", entity_id=org_id, organization_id=org_id, ip=ctx.ip)

