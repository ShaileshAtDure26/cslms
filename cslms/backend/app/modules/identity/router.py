"""/api/v1/auth — native OIDC-compatible token service (PORT-01, AUTH-02, F-15).

* Argon2id password verification with constant-time behaviour for unknown accounts.
* Account lockout after N failures (brute-force protection).
* Short-lived JWT access token + opaque rotating refresh token (hash stored).
  Refresh-token reuse ⇒ the whole session family is revoked (theft detection).
* Optional TOTP MFA; when enabled, login requires ``totp_code``.
"""

from __future__ import annotations

import datetime as dt
import uuid

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select, update

from app.core import settings_store
from app.core.audit import audit
from app.core.config import get_settings
from app.core.db import SYSTEM_CONTEXT, bind_context, get_sessionmaker
from app.core.errors import Unauthorized, Unprocessable
from app.core.principal import Ctx, utcnow
from app.core.ratelimit import limiter
from app.core.security import (
    create_access_token,
    decrypt_secret,
    encrypt_secret,
    hash_password,
    new_opaque_token,
    new_totp_secret,
    sha256_hex,
    totp_uri,
    validate_password_policy,
    verify_password,
    verify_totp,
)
from app.models import RefreshToken, User, UserStatus
from app.modules.identity import tokens

router = APIRouter(prefix="/api/v1/auth", tags=["auth"])


class LoginRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    email: str = Field(min_length=3, max_length=320)   # no syntax oracle at login
    password: str = Field(min_length=1, max_length=256)
    totp_code: str | None = Field(default=None, max_length=10)
    # Browser clients: refresh token goes into an HttpOnly cookie, never into JS.
    use_cookie: bool = False


class RefreshRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    refresh_token: str | None = Field(default=None, min_length=20, max_length=200)


class TokenResponse(BaseModel):
    access_token: str
    refresh_token: str | None = None
    token_type: str = "bearer"
    expires_in: int


REFRESH_COOKIE = "cslms_rt"
COOKIE_PATH = "/api/v1/auth"


def _set_cookie(response: Response, token: str) -> None:
    s = get_settings()
    response.set_cookie(REFRESH_COOKIE, token, max_age=s.refresh_token_ttl_seconds, httponly=True,
                        secure=s.environment in ("production", "staging"), samesite="strict", path=COOKIE_PATH)


def _clear_cookie(response: Response) -> None:
    response.delete_cookie(REFRESH_COOKIE, path=COOKIE_PATH)


def _incoming_refresh(body: RefreshRequest | None, request: Request) -> tuple[str | None, bool]:
    if body and body.refresh_token:
        return body.refresh_token, False
    return request.cookies.get(REFRESH_COOKIE), True


class MfaVerify(BaseModel):
    model_config = ConfigDict(extra="forbid")
    code: str = Field(min_length=6, max_length=10)


_GENERIC = "Invalid email, password or verification code"
SSO_ONLY = "Your organization signs in with single sign-on. Use “Continue with SSO”."


async def sso_enforced(db, org_id: uuid.UUID) -> bool:
    """Passwords are disabled for organisations whose identity provider enforces SSO (Phase 8.1)."""
    from sqlalchemy import text
    return bool((await db.execute(text("""SELECT 1 FROM identity_providers
        WHERE organization_id = :o AND is_enabled AND enforce_sso"""), {"o": org_id})).first())


class _SystemSession:
    """Session in SYSTEM context with explicit commits (closing rolls back the rest)."""

    async def __aenter__(self):
        self.db = get_sessionmaker()()
        await bind_context(self.db, SYSTEM_CONTEXT)
        return self.db

    async def __aexit__(self, *exc):
        await self.db.close()


async def _issue(session, user: User, family: uuid.UUID, request: Request) -> TokenResponse:
    s = get_settings()
    raw, digest = new_opaque_token()
    session.add(RefreshToken(user_id=user.id, family_id=family, token_hash=digest,
                             expires_at=utcnow() + dt.timedelta(seconds=s.refresh_token_ttl_seconds),
                             ip=request.client.host if request.client else None,
                             user_agent=(request.headers.get("user-agent") or "")[:255]))
    access, ttl = create_access_token(user_id=user.id, org_id=user.organization_id, kind=user.kind.value,
                                      session_family=family, mfa=user.mfa_enabled)
    return TokenResponse(access_token=access, refresh_token=raw, expires_in=ttl)


@router.post("/login", response_model=TokenResponse, dependencies=[Depends(limiter("login", "login_rate_per_minute"))])
async def login(body: LoginRequest, request: Request, response: Response) -> TokenResponse:
    ip = request.client.host if request.client else None
    async with _SystemSession() as db:
        policy = await settings_store.section(db, "security")      # admin-editable lockout policy
        user = (await db.execute(select(User).where(User.email == body.email).with_for_update())).scalar_one_or_none()
        now = utcnow()
        pw_ok = verify_password(body.password, user.password_hash if user else None)  # always hashes
        if user is None:
            raise Unauthorized(_GENERIC)
        if await sso_enforced(db, user.organization_id):
            raise Unauthorized(SSO_ONLY)
        locked = user.locked_until is not None and user.locked_until > now
        mfa_ok = True
        if user.mfa_enabled:
            secret = decrypt_secret(user.mfa_secret or "")
            mfa_ok = bool(secret and body.totp_code and verify_totp(secret, body.totp_code))
        if locked or not pw_ok or not mfa_ok or user.status.value != "active":
            if not locked and not pw_ok:
                user.failed_logins += 1
                if user.failed_logins >= int(policy["login_max_failures"]):
                    user.locked_until = now + dt.timedelta(minutes=int(policy["lockout_minutes"]))
                    user.failed_logins = 0
            await audit(db, actor_id=user.id, actor_kind="system", action="auth.login_failed", entity_type="user",
                        entity_id=user.id, organization_id=user.organization_id,
                        after={"locked": locked, "mfa_required": user.mfa_enabled}, ip=ip)
            await db.commit()  # persist the failure counter, then reject
            raise Unauthorized(_GENERIC)
        user.failed_logins, user.locked_until, user.last_login_at = 0, None, now
        tokens = await _issue(db, user, uuid.uuid4(), request)
        await audit(db, actor_id=user.id, actor_kind=user.kind.value, action="auth.login", entity_type="user",
                    entity_id=user.id, organization_id=user.organization_id, ip=ip)
        await db.commit()
        if body.use_cookie:
            _set_cookie(response, tokens.refresh_token or "")
            tokens.refresh_token = None
        return tokens


@router.post("/refresh", response_model=TokenResponse, dependencies=[Depends(limiter("refresh", "login_rate_per_minute"))])
async def refresh(request: Request, response: Response, body: RefreshRequest | None = None) -> TokenResponse:
    raw, via_cookie = _incoming_refresh(body, request)
    if not raw:
        raise Unauthorized("Invalid or expired credentials")
    async with _SystemSession() as db:
        rt = (await db.execute(select(RefreshToken).where(RefreshToken.token_hash == sha256_hex(raw))
                               .with_for_update())).scalar_one_or_none()
        now = utcnow()
        if rt is None or rt.revoked_at is not None or rt.expires_at <= now:
            raise Unauthorized("Invalid or expired credentials")
        if rt.used_at is not None:
            # Reuse of a rotated token: assume theft, kill the whole family.
            await db.execute(update(RefreshToken).where(RefreshToken.family_id == rt.family_id,
                                                        RefreshToken.revoked_at.is_(None)).values(revoked_at=now))
            await audit(db, actor_id=rt.user_id, actor_kind="system", action="auth.refresh_reuse_detected",
                        entity_type="user", entity_id=rt.user_id, organization_id=None,
                        ip=request.client.host if request.client else None)
            await db.commit()
            raise Unauthorized("Invalid or expired credentials")
        user = (await db.execute(select(User).where(User.id == rt.user_id))).scalar_one()
        if user.status.value != "active":
            raise Unauthorized("Invalid or expired credentials")
        rt.used_at = now
        tokens = await _issue(db, user, rt.family_id, request)
        await db.commit()
        if via_cookie:
            _set_cookie(response, tokens.refresh_token or "")
            tokens.refresh_token = None
        return tokens


@router.post("/logout", status_code=204, response_model=None)
async def logout(request: Request, response: Response, body: RefreshRequest | None = None) -> None:
    raw, _ = _incoming_refresh(body, request)
    _clear_cookie(response)
    if not raw:
        return
    async with _SystemSession() as db:
        rt = (await db.execute(select(RefreshToken).where(
            RefreshToken.token_hash == sha256_hex(raw)))).scalar_one_or_none()
        if rt is not None:
            await db.execute(update(RefreshToken).where(RefreshToken.family_id == rt.family_id,
                                                        RefreshToken.revoked_at.is_(None)).values(revoked_at=utcnow()))
            await db.commit()


@router.get("/me")
async def me(ctx: Ctx) -> dict:
    p = ctx.principal
    from app.core.rbac import ROLES
    perms = sorted({perm for r in p.roles if r in ROLES for perm in ROLES[r].permissions})
    return {"id": p.user_id, "email": p.email, "display_name": p.display_name, "kind": p.kind,
            "organization_id": p.organization_id, "organization_name": p.organization_name,
            "roles": [{"role": g.role, "scope_type": g.scope_type, "scope_id": g.scope_id} for g in p.grants],
            "permissions": perms, "mfa_enabled": p.mfa_enabled, "mfa_required": p.mfa_required}


@router.post("/mfa/setup", summary="Start TOTP enrolment; returns provisioning URI")
async def mfa_setup(ctx: Ctx) -> dict:
    await bind_context(ctx.db, SYSTEM_CONTEXT)
    user = (await ctx.db.execute(select(User).where(User.id == ctx.principal.user_id))).scalar_one()
    if user.mfa_enabled:
        raise Unprocessable("MFA is already enabled")
    secret = new_totp_secret()
    user.mfa_secret = encrypt_secret(secret)
    return {"otpauth_uri": totp_uri(secret, user.email), "secret": secret}


@router.post("/mfa/verify", summary="Confirm TOTP enrolment")
async def mfa_verify(ctx: Ctx, body: MfaVerify) -> dict:
    await bind_context(ctx.db, SYSTEM_CONTEXT)
    user = (await ctx.db.execute(select(User).where(User.id == ctx.principal.user_id))).scalar_one()
    secret = decrypt_secret(user.mfa_secret or "")
    if not secret or not verify_totp(secret, body.code):
        raise Unprocessable("Invalid verification code")
    user.mfa_enabled = True
    await audit(ctx.db, actor_id=user.id, actor_kind=ctx.principal.kind, action="auth.mfa_enabled",
                entity_type="user", entity_id=user.id, organization_id=user.organization_id, ip=ctx.ip)
    return {"mfa_enabled": True}



# ------------------------------------------------- invitations & password reset (Phase 5) --

class TokenOnly(BaseModel):
    model_config = ConfigDict(extra="forbid")
    token: str = Field(min_length=20, max_length=100)


class SetPassword(TokenOnly):
    password: str = Field(min_length=1, max_length=256)


class ForgotRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    email: str = Field(min_length=3, max_length=320)


async def _check_password(db, password: str) -> None:
    policy = await settings_store.section(db, "security")
    try:
        validate_password_policy(password, int(policy["password_min_length"]))
    except ValueError as e:
        raise Unprocessable(str(e)) from None


@router.post("/invite/inspect", summary="Validate an invitation link (no auth)",
             dependencies=[Depends(limiter("invite", "login_rate_per_minute"))])
async def inspect_invite(body: TokenOnly) -> dict:
    async with _SystemSession() as db:
        info = await tokens.peek(db, body.token, "invite")
        policy = await settings_store.section(db, "security")
        sso = bool(info) and await sso_enforced(db, info["organization_id"])  # type: ignore[index]
    if info is None:
        raise Unprocessable(tokens.INVALID)
    return {"email": info["email"], "display_name": info["display_name"], "organization": info["organization_name"],
            "password_min_length": policy["password_min_length"], "sso_required": sso}


@router.post("/invite/accept", summary="Accept an invitation and set the password (no auth)",
             dependencies=[Depends(limiter("invite", "login_rate_per_minute"))])
async def accept_invite(body: SetPassword, request: Request) -> dict:
    async with _SystemSession() as db:
        await _check_password(db, body.password)
        info = await tokens.peek(db, body.token, "invite")
        if info and await sso_enforced(db, info["organization_id"]):
            raise Unprocessable(SSO_ONLY)
        row = await tokens.consume(db, body.token, "invite")
        if row is None:
            raise Unprocessable(tokens.INVALID)
        user = (await db.execute(select(User).where(User.id == row["user_id"]).with_for_update())).scalar_one()
        if user.status.value not in ("invited", "active"):
            raise Unprocessable(tokens.INVALID)
        user.password_hash = hash_password(body.password)
        user.status = UserStatus.active
        user.failed_logins, user.locked_until = 0, None
        await audit(db, actor_id=user.id, actor_kind=user.kind.value, action="auth.invite_accepted", entity_type="user",
                    entity_id=user.id, organization_id=user.organization_id,
                    ip=request.client.host if request.client else None)
        await db.commit()
    return {"status": "active", "email": user.email}


@router.post("/password/forgot", status_code=202, summary="Request a reset link (always 202: no account oracle)",
             dependencies=[Depends(limiter("forgot", "login_rate_per_minute"))])
async def forgot_password(body: ForgotRequest, request: Request) -> dict:
    async with _SystemSession() as db:
        user = (await db.execute(select(User).where(User.email == body.email.strip()))).scalar_one_or_none()
        if user is not None and user.status.value == "active" and user.kind.value != "service"                 and not await sso_enforced(db, user.organization_id):
            policy = await settings_store.section(db, "security")
            await tokens.issue(db, user_id=user.id, organization_id=user.organization_id, purpose="password_reset",
                               valid_for=dt.timedelta(minutes=int(policy["reset_valid_minutes"])), created_by=None)
            await audit(db, actor_id=user.id, actor_kind="system", action="auth.reset_requested", entity_type="user",
                        entity_id=user.id, organization_id=user.organization_id,
                        ip=request.client.host if request.client else None)
            await db.commit()
    return {"status": "If the address belongs to an active account, a reset link has been sent."}


@router.post("/password/reset", summary="Set a new password with a reset link (no auth)",
             dependencies=[Depends(limiter("forgot", "login_rate_per_minute"))])
async def reset_password(body: SetPassword, request: Request) -> dict:
    async with _SystemSession() as db:
        await _check_password(db, body.password)
        row = await tokens.consume(db, body.token, "password_reset")
        if row is None:
            raise Unprocessable(tokens.INVALID)
        user = (await db.execute(select(User).where(User.id == row["user_id"]).with_for_update())).scalar_one()
        if user.status.value != "active" or await sso_enforced(db, user.organization_id):
            raise Unprocessable(tokens.INVALID)
        user.password_hash = hash_password(body.password)
        user.failed_logins, user.locked_until = 0, None
        # A reset ends every existing session (possible compromise).
        await db.execute(update(RefreshToken).where(RefreshToken.user_id == user.id, RefreshToken.revoked_at.is_(None))
                         .values(revoked_at=utcnow()))
        await audit(db, actor_id=user.id, actor_kind=user.kind.value, action="auth.password_reset", entity_type="user",
                    entity_id=user.id, organization_id=user.organization_id,
                    ip=request.client.host if request.client else None)
        await db.commit()
    return {"status": "Password updated. Sign in with your new password."}


@router.get("/branding", summary="Public branding for login screens (no auth)")
async def branding() -> dict:
    async with _SystemSession() as db:
        b = await settings_store.section(db, "branding")
    return {k: b[k] for k in ("product_name", "portal_title", "portal_welcome", "support_email")}
