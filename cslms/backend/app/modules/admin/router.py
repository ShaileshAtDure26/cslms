"""Organizations, users & role grants, projects (Phase 1 core CRUD).

Role-grant rules (AUTH-01, SEC-02, SEC-08):
* customer users may only hold customer roles scoped to their own org;
* staff users may only hold staff roles;
* customer managers may invite users into their own org as ``customer_user`` only;
* nobody can grant themselves anything.
"""

from __future__ import annotations

import datetime as dt
import uuid
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Query, status
from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator
from sqlalchemy import delete, insert, select, text
from sqlalchemy.exc import IntegrityError

from app.core.audit import audit
from app.core.db import elevated
from app.core.errors import Conflict, Forbidden, NotFound, Unprocessable
from app.core.principal import Ctx
from app.core.rbac import ROLES
from app.core.sanitize import clean_text
from app.core.security import hash_password, validate_password_policy
from app.models import (
    Component,
    Organization,
    OrgKind,
    PrincipalKind,
    Project,
    ProjectCustomer,
    ScopeType,
    User,
    UserRole,
    UserStatus,
)

orgs = APIRouter(prefix="/api/v1/organizations", tags=["organizations"])
users = APIRouter(prefix="/api/v1/users", tags=["users"])
projects = APIRouter(prefix="/api/v1/projects", tags=["projects"])

CODE = Field(pattern=r"^[A-Z][A-Z0-9]{1,9}$")


class _In(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


# ======================================================== organizations ====

class OrgCreate(_In):
    name: str = Field(min_length=1, max_length=255)
    short_code: str = CODE
    tenant_tier: Literal["basic", "standard", "premium", "enterprise"] = "standard"
    _c = field_validator("name")(clean_text)


class OrgUpdate(_In):
    name: str | None = Field(default=None, min_length=1, max_length=255)
    tenant_tier: Literal["basic", "standard", "premium", "enterprise"] | None = None
    is_active: bool | None = None


class OrgOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    name: str
    short_code: str
    kind: OrgKind
    tenant_tier: str
    is_active: bool
    created_at: dt.datetime
    legal_hold_reason: str | None = None


async def _code_free(ctx: Ctx, code: str) -> None:
    """Org short codes and project keys share one namespace (ticket key prefixes, F-05)."""
    async with elevated(ctx.db):
        taken = (await ctx.db.execute(select(Organization.id).where(Organization.short_code == code))).first() or \
                (await ctx.db.execute(select(Project.id).where(Project.key == code))).first()
    if taken:
        raise Conflict(f"Code {code} is already in use by an organization or project")


@orgs.post("", status_code=status.HTTP_201_CREATED, response_model=OrgOut)
async def create_org(ctx: Ctx, body: OrgCreate):
    ctx.principal.require("org.manage")
    await _code_free(ctx, body.short_code)
    o = Organization(name=body.name, short_code=body.short_code, kind=OrgKind.customer, tenant_tier=body.tenant_tier)
    ctx.db.add(o)
    await ctx.db.flush()
    await ctx.db.refresh(o)
    await audit(ctx.db, actor_id=ctx.principal.user_id, actor_kind="staff", action="org.create",
                entity_type="organization", entity_id=o.id, organization_id=o.id,
                after=body.model_dump(), ip=ctx.ip)
    return o


@orgs.get("", response_model=list[OrgOut])
async def list_orgs(ctx: Ctx, limit: int = Query(default=100, ge=1, le=100), offset: int = Query(default=0, ge=0)):
    ctx.principal.require("org.read")
    stmt = select(Organization).order_by(Organization.name).limit(limit).offset(offset)
    return list((await ctx.db.execute(stmt)).scalars())    # RLS restricts to scope


@orgs.get("/{org_id}", response_model=OrgOut)
async def get_org(ctx: Ctx, org_id: UUID):
    if not (ctx.principal.has("org.read") or ctx.principal.organization_id == org_id):
        raise NotFound()
    o = (await ctx.db.execute(select(Organization).where(Organization.id == org_id))).scalar_one_or_none()
    if o is None:
        raise NotFound()
    return o


@orgs.patch("/{org_id}", response_model=OrgOut)
async def update_org(ctx: Ctx, org_id: UUID, body: OrgUpdate):
    ctx.principal.require("org.manage")
    o = (await ctx.db.execute(select(Organization).where(Organization.id == org_id))).scalar_one_or_none()
    if o is None:
        raise NotFound()
    changes = body.model_dump(exclude_unset=True)
    if o.kind == OrgKind.internal and changes.get("is_active") is False:
        raise Unprocessable("The internal organization cannot be deactivated")
    before = {k: getattr(o, k) for k in changes}
    for k, v in changes.items():
        setattr(o, k, v)
    await ctx.db.flush()
    await ctx.db.refresh(o)
    await audit(ctx.db, actor_id=ctx.principal.user_id, actor_kind="staff", action="org.update",
                entity_type="organization", entity_id=o.id, organization_id=o.id, before=before, after=changes, ip=ctx.ip)
    return o


# ================================================================ users ====

class UserCreate(_In):
    email: EmailStr
    display_name: str = Field(min_length=1, max_length=255)
    # Omit the password to send an invitation e-mail (recommended); the user sets it themselves.
    password: str | None = Field(default=None, min_length=12, max_length=256)
    organization_id: UUID | None = None     # admins only; customer admins: forced to own org
    role: str = "customer_user"
    _c = field_validator("display_name")(clean_text)

    @field_validator("password")
    @classmethod
    def _policy(cls, v: str | None) -> str | None:
        if v is not None:
            validate_password_policy(v)
        return v


CUSTOMER_ADMIN_ROLES = ("customer_user", "customer_manager")


async def manageable_user(ctx: Ctx, user_id: UUID, *, for_update: bool = False) -> User:
    """Target user the caller may administer: platform admins (user.manage) - anyone in scope;
    customer admins (user.invite) - customer users of their own org only. Else 404."""
    p = ctx.principal
    stmt = select(User).where(User.id == user_id)
    if for_update:
        stmt = stmt.with_for_update()
    u = (await ctx.db.execute(stmt)).scalar_one_or_none()
    if u is None:
        raise NotFound()
    if p.has("user.manage"):
        return u
    if (p.is_customer and p.has("user.invite", org_id=p.organization_id) and u.organization_id == p.organization_id
            and u.kind == PrincipalKind.customer):
        return u
    raise NotFound()


async def _check_email_domain(org: Organization, email: str) -> None:
    allowed = [d.lower().lstrip("@") for d in (org.settings or {}).get("allowed_email_domains") or []]
    if allowed and email.rsplit("@", 1)[-1].lower() not in allowed:
        raise Unprocessable(f"E-mail domain not allowed for {org.name}; allowed: {', '.join(allowed)}")


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    organization_id: UUID
    email: str
    display_name: str
    kind: PrincipalKind
    status: UserStatus
    mfa_enabled: bool
    last_login_at: dt.datetime | None = None
    created_at: dt.datetime
    roles: list[str] = []


class StatusChange(_In):
    status: Literal["active", "suspended", "deactivated"]
    reason: str = Field(min_length=3, max_length=500)


class RoleGrant(_In):
    role: str
    scope_type: Literal["global", "organization", "project"]
    scope_id: UUID | None = None
    valid_to: dt.datetime | None = None
    reason: str = Field(min_length=3, max_length=500)


async def _grant(ctx: Ctx, user: User, g: RoleGrant) -> dict:
    p = ctx.principal
    if user.id == p.user_id:
        raise Forbidden("You cannot change your own role grants")
    rd = ROLES.get(g.role)
    if rd is None:
        raise Unprocessable("Unknown role")
    if rd.principal_kind != ("customer" if user.kind == PrincipalKind.customer else "staff"):
        raise Unprocessable("Role is not valid for this kind of user")
    if user.kind == PrincipalKind.customer and (g.scope_type != "organization" or g.scope_id != user.organization_id):
        raise Unprocessable("Customer roles must be scoped to the user's own organization")
    if (g.scope_type == "global") != (g.scope_id is None):
        raise Unprocessable("scope_id is required unless scope_type is global")
    if g.scope_type == "project":
        if not (await ctx.db.execute(select(Project.id).where(Project.id == g.scope_id))).first():
            raise NotFound()
    grant_id = uuid.uuid4()
    try:
        async with ctx.db.begin_nested():
            # No RETURNING: a customer manager may write this row but not read it back (RLS).
            await ctx.db.execute(insert(UserRole).values(
                id=grant_id, user_id=user.id, role_code=g.role, scope_type=ScopeType(g.scope_type),
                scope_id=g.scope_id, granted_by=p.user_id, valid_to=g.valid_to))
    except IntegrityError:
        raise Conflict("Grant already exists") from None
    await audit(ctx.db, actor_id=p.user_id, actor_kind=p.kind, action="role.grant", entity_type="user",
                entity_id=user.id, organization_id=user.organization_id,
                after={"role": g.role, "scope_type": g.scope_type, "scope_id": g.scope_id, "reason": g.reason}, ip=ctx.ip)
    return {"id": grant_id, "role": g.role, "scope_type": g.scope_type, "scope_id": g.scope_id}


@users.post("", status_code=status.HTTP_201_CREATED, response_model=UserOut)
async def create_user(ctx: Ctx, body: UserCreate):
    p = ctx.principal
    if p.has("user.manage"):
        org_id = body.organization_id or p.organization_id
    elif p.is_customer and p.has("user.invite", org_id=p.organization_id):
        if body.organization_id not in (None, p.organization_id) or body.role not in CUSTOMER_ADMIN_ROLES:
            raise Forbidden("Customer admins may only add end-users or admins to their own organization")
        org_id = p.organization_id
    else:
        raise Forbidden("Missing permission: user.manage")
    org = (await ctx.db.execute(select(Organization).where(Organization.id == org_id))).scalar_one_or_none()
    if org is None:
        raise NotFound()
    kind = PrincipalKind.staff if org.kind == OrgKind.internal else PrincipalKind.customer
    await _check_email_domain(org, body.email)
    async with elevated(ctx.db):  # global e-mail uniqueness without exposing other tenants
        exists = (await ctx.db.execute(select(User.id).where(User.email == body.email))).first()
    if exists:
        raise Conflict("A user with this e-mail cannot be created")
    invite = body.password is None
    u = User(organization_id=org.id, email=body.email, display_name=body.display_name, kind=kind,
             password_hash=None if invite else hash_password(body.password),
             status=UserStatus.invited if invite else UserStatus.active)
    ctx.db.add(u)
    await ctx.db.flush()
    await ctx.db.refresh(u)
    await audit(ctx.db, actor_id=p.user_id, actor_kind=p.kind, action="user.create", entity_type="user",
                entity_id=u.id, organization_id=org.id, after={"email": body.email, "kind": kind.value}, ip=ctx.ip)
    scope = ("organization", org.id) if kind == PrincipalKind.customer else ("global", None)
    await _grant(ctx, u, RoleGrant(role=body.role, scope_type=scope[0], scope_id=scope[1], reason="initial role"))
    if invite:
        await send_invitation(ctx, u)
    out = UserOut.model_validate(u)
    out.roles = [body.role]
    return out


async def send_invitation(ctx: Ctx, u: User) -> None:
    from app.core.settings_store import section
    from app.modules.identity import tokens
    async with elevated(ctx.db):
        hours = int((await section(ctx.db, "security"))["invite_valid_hours"])
    await tokens.issue(ctx.db, user_id=u.id, organization_id=u.organization_id, purpose="invite",
                       valid_for=dt.timedelta(hours=hours), created_by=ctx.principal.user_id)
    await audit(ctx.db, actor_id=ctx.principal.user_id, actor_kind=ctx.principal.kind, action="user.invited",
                entity_type="user", entity_id=u.id, organization_id=u.organization_id,
                after={"email": u.email, "valid_hours": hours}, ip=ctx.ip)


@users.get("", response_model=list[UserOut])
async def list_users(ctx: Ctx, organization_id: UUID | None = None,
                     kind: Literal["customer", "staff", "service"] | None = None,
                     status_: Literal["invited", "active", "suspended", "deactivated"] | None = Query(None, alias="status"),
                     q: str | None = Query(default=None, max_length=100),
                     limit: int = Query(default=100, ge=1, le=100), offset: int = Query(default=0, ge=0)):
    p = ctx.principal
    if not p.has("user.read"):
        raise Forbidden("Missing permission: user.read")
    stmt = select(User).order_by(User.display_name).limit(limit).offset(offset)
    if p.is_customer:
        stmt = stmt.where(User.organization_id == p.organization_id)
    elif organization_id:
        stmt = stmt.where(User.organization_id == organization_id)
    if kind:
        stmt = stmt.where(User.kind == PrincipalKind(kind))
    if status_:
        stmt = stmt.where(User.status == UserStatus(status_))
    if q:
        like = f"%{q.strip()}%"
        stmt = stmt.where((User.email.ilike(like)) | (User.display_name.ilike(like)))
    rows = list((await ctx.db.execute(stmt)).scalars())
    roles: dict[UUID, list[str]] = {}
    if rows:
        for uid, role in (await ctx.db.execute(select(UserRole.user_id, UserRole.role_code)
                                               .where(UserRole.user_id.in_([u.id for u in rows])))).all():
            roles.setdefault(uid, []).append(role)
    return [UserOut.model_validate(u).model_copy(update={"roles": sorted(roles.get(u.id, []))}) for u in rows]


@users.post("/{user_id}/status", response_model=UserOut)
async def change_status(ctx: Ctx, user_id: UUID, body: StatusChange):
    if user_id == ctx.principal.user_id:
        raise Forbidden("You cannot change your own status")
    u = await manageable_user(ctx, user_id, for_update=True)
    before = u.status.value
    if before == "invited" and body.status == "active":
        raise Unprocessable("Invited users become active by accepting their invitation")
    u.status = UserStatus(body.status)
    await ctx.db.flush()
    if body.status != "active":           # suspension/deactivation ends every session immediately
        async with elevated(ctx.db):
            await ctx.db.execute(text("UPDATE refresh_tokens SET revoked_at = now() WHERE user_id = :u "
                                      "AND revoked_at IS NULL"), {"u": u.id})
    await audit(ctx.db, actor_id=ctx.principal.user_id, actor_kind="staff", action="user.status", entity_type="user",
                entity_id=u.id, organization_id=u.organization_id, before={"status": before},
                after={"status": body.status, "reason": body.reason}, ip=ctx.ip)
    return u


@users.post("/{user_id}/roles", status_code=status.HTTP_201_CREATED)
async def grant_role(ctx: Ctx, user_id: UUID, body: RoleGrant):
    u = await manageable_user(ctx, user_id)
    if not ctx.principal.has("user.manage") and body.role not in CUSTOMER_ADMIN_ROLES:
        raise Forbidden("Customer admins can only assign customer roles")
    return await _grant(ctx, u, body)


@users.delete("/{user_id}/roles/{grant_id}", status_code=204)
async def revoke_role(ctx: Ctx, user_id: UUID, grant_id: UUID):
    if user_id == ctx.principal.user_id:
        raise Forbidden("You cannot change your own role grants")
    await manageable_user(ctx, user_id)
    res = await ctx.db.execute(delete(UserRole).where(UserRole.id == grant_id, UserRole.user_id == user_id)
                               .returning(UserRole.role_code))   # RLS limits customer admins to customer roles
    role = res.scalar_one_or_none()
    if role is None:
        raise NotFound()
    await audit(ctx.db, actor_id=ctx.principal.user_id, actor_kind="staff", action="role.revoke", entity_type="user",
                entity_id=user_id, organization_id=None, before={"grant_id": grant_id, "role": role}, ip=ctx.ip)


class UserPatch(_In):
    display_name: str | None = Field(default=None, min_length=1, max_length=255)
    timezone: str | None = Field(default=None, max_length=64)
    _c = field_validator("display_name")(clean_text)

    @field_validator("timezone")
    @classmethod
    def _tz(cls, v: str | None) -> str | None:
        if v is not None:
            from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
            try:
                ZoneInfo(v)
            except (ZoneInfoNotFoundError, ValueError):
                raise ValueError("unknown IANA timezone") from None
        return v


@users.get("/{user_id}", summary="User detail with role grants")
async def get_user(ctx: Ctx, user_id: UUID):
    p = ctx.principal
    if not (p.has("user.read") or p.has("user.manage")):
        raise NotFound()
    u = (await ctx.db.execute(select(User).where(User.id == user_id))).scalar_one_or_none()
    if u is None or (p.is_customer and u.organization_id != p.organization_id):
        raise NotFound()
    grants = (await ctx.db.execute(select(UserRole).where(UserRole.user_id == u.id)
                                   .order_by(UserRole.created_at))).scalars().all()
    org = (await ctx.db.execute(select(Organization.name).where(Organization.id == u.organization_id))).scalar_one()
    return {**UserOut.model_validate(u).model_dump(), "timezone": u.timezone, "organization_name": org,
            "locked": bool(u.locked_until and u.locked_until > dt.datetime.now(dt.UTC)),
            "grants": [{"id": g.id, "role": g.role_code, "role_name": ROLES[g.role_code].name if g.role_code in ROLES
                        else g.role_code, "scope_type": g.scope_type.value, "scope_id": g.scope_id,
                        "valid_to": g.valid_to, "created_at": g.created_at} for g in grants]}


@users.patch("/{user_id}", response_model=UserOut)
async def patch_user(ctx: Ctx, user_id: UUID, body: UserPatch):
    u = await manageable_user(ctx, user_id, for_update=True)
    ch = body.model_dump(exclude_unset=True)
    before = {k: getattr(u, k) for k in ch}
    for k, v in ch.items():
        setattr(u, k, v)
    await ctx.db.flush()
    await audit(ctx.db, actor_id=ctx.principal.user_id, actor_kind=ctx.principal.kind, action="user.update",
                entity_type="user", entity_id=u.id, organization_id=u.organization_id, before=before, after=ch,
                ip=ctx.ip)
    return u


@users.post("/{user_id}/resend-invitation", status_code=202)
async def resend_invitation(ctx: Ctx, user_id: UUID):
    u = await manageable_user(ctx, user_id)
    if u.status != UserStatus.invited:
        raise Conflict("Only users who have not accepted their invitation can be re-invited")
    await send_invitation(ctx, u)
    return {"status": "Invitation sent"}


@users.post("/{user_id}/send-password-reset", status_code=202)
async def admin_password_reset(ctx: Ctx, user_id: UUID):
    from app.core.settings_store import section
    from app.modules.identity import tokens
    u = await manageable_user(ctx, user_id)
    if u.status != UserStatus.active or u.kind == PrincipalKind.service:
        raise Conflict("Password resets can only be sent to active people")
    async with elevated(ctx.db):
        minutes = int((await section(ctx.db, "security"))["reset_valid_minutes"])
    await tokens.issue(ctx.db, user_id=u.id, organization_id=u.organization_id, purpose="password_reset",
                       valid_for=dt.timedelta(minutes=minutes), created_by=ctx.principal.user_id)
    await audit(ctx.db, actor_id=ctx.principal.user_id, actor_kind=ctx.principal.kind, action="user.reset_sent",
                entity_type="user", entity_id=u.id, organization_id=u.organization_id, ip=ctx.ip)
    return {"status": "Password reset link sent"}


@users.post("/{user_id}/mfa-reset", summary="Remove a user's authenticator (lost device); ends their sessions")
async def mfa_reset(ctx: Ctx, user_id: UUID):
    ctx.principal.require("user.manage")
    if user_id == ctx.principal.user_id:
        raise Forbidden("You cannot reset your own MFA")
    u = await manageable_user(ctx, user_id, for_update=True)
    u.mfa_enabled, u.mfa_secret = False, None
    await ctx.db.flush()
    async with elevated(ctx.db):
        await ctx.db.execute(text("UPDATE refresh_tokens SET revoked_at = now() WHERE user_id = :u "
                                  "AND revoked_at IS NULL"), {"u": u.id})
    await audit(ctx.db, actor_id=ctx.principal.user_id, actor_kind="staff", action="user.mfa_reset",
                entity_type="user", entity_id=u.id, organization_id=u.organization_id, ip=ctx.ip)
    return {"mfa_enabled": False}


@users.post("/{user_id}/unlock", summary="Clear a login lockout")
async def unlock_user(ctx: Ctx, user_id: UUID):
    u = await manageable_user(ctx, user_id, for_update=True)
    u.failed_logins, u.locked_until = 0, None
    await ctx.db.flush()
    await audit(ctx.db, actor_id=ctx.principal.user_id, actor_kind=ctx.principal.kind, action="user.unlock",
                entity_type="user", entity_id=u.id, organization_id=u.organization_id, ip=ctx.ip)
    return {"locked": False}


roles_router = APIRouter(prefix="/api/v1/roles", tags=["users"])


@roles_router.get("", summary="Role catalogue (what each role may do)")
async def role_catalogue(ctx: Ctx):
    if not (ctx.principal.has("user.manage") or ctx.principal.has("user.invite")):
        raise Forbidden("Missing permission: user.manage")
    from app.core.rbac import PERMISSIONS
    out = [{"code": r.code, "name": r.name, "kind": r.principal_kind, "description": r.description,
            "permissions": [{"code": c, "description": PERMISSIONS[c]} for c in sorted(r.permissions)]}
           for r in ROLES.values()]
    if ctx.principal.is_customer:
        out = [r for r in out if r["code"] in CUSTOMER_ADMIN_ROLES]
    return out


# ============================================================= projects ====

class ProjectCreate(_In):
    key: str = CODE
    name: str = Field(min_length=1, max_length=255)
    description: str = Field(default="", max_length=10_000)
    _c = field_validator("name", "description")(clean_text)


class ProjectOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    key: str
    name: str
    description: str
    is_active: bool


class ComponentCreate(_In):
    name: str = Field(min_length=1, max_length=255)
    is_customer_visible: bool = True


@projects.post("", status_code=status.HTTP_201_CREATED, response_model=ProjectOut)
async def create_project(ctx: Ctx, body: ProjectCreate):
    p = ctx.principal
    p.require("project.manage")
    await _code_free(ctx, body.key)
    pr = Project(organization_id=p.internal_org_id, key=body.key, name=body.name, description=body.description)
    ctx.db.add(pr)
    await ctx.db.flush()
    await ctx.db.refresh(pr)
    await audit(ctx.db, actor_id=p.user_id, actor_kind="staff", action="project.create", entity_type="project",
                entity_id=pr.id, organization_id=p.internal_org_id, after=body.model_dump(), ip=ctx.ip)
    return pr


@projects.get("", response_model=list[ProjectOut])
async def list_projects(ctx: Ctx):
    ctx.principal.require("project.read")
    stmt = select(Project).where(Project.is_active.is_(True)).order_by(Project.key)
    pids = ctx.principal.project_ids
    if pids is not None:
        stmt = stmt.where(Project.id.in_(pids))
    return list((await ctx.db.execute(stmt)).scalars())  # customers: RLS → subscribed projects only


@projects.post("/{project_id}/customers/{org_id}", status_code=204,
               summary="Subscribe a customer organization to a project")
async def subscribe_customer(ctx: Ctx, project_id: UUID, org_id: UUID):
    ctx.principal.require("project.manage")
    org = (await ctx.db.execute(select(Organization).where(Organization.id == org_id))).scalar_one_or_none()
    pr = (await ctx.db.execute(select(Project).where(Project.id == project_id))).scalar_one_or_none()
    if org is None or pr is None or org.kind != OrgKind.customer:
        raise NotFound()
    if (await ctx.db.execute(select(ProjectCustomer).where(
            ProjectCustomer.project_id == project_id, ProjectCustomer.organization_id == org_id))).first():
        return
    ctx.db.add(ProjectCustomer(project_id=project_id, organization_id=org_id))
    await audit(ctx.db, actor_id=ctx.principal.user_id, actor_kind="staff", action="project.subscribe",
                entity_type="project", entity_id=project_id, organization_id=org_id, ip=ctx.ip)


@projects.post("/{project_id}/components", status_code=status.HTTP_201_CREATED)
async def create_component(ctx: Ctx, project_id: UUID, body: ComponentCreate):
    ctx.principal.require("project.manage")
    if not (await ctx.db.execute(select(Project.id).where(Project.id == project_id))).first():
        raise NotFound()
    c = Component(project_id=project_id, name=clean_text(body.name), is_customer_visible=body.is_customer_visible)
    ctx.db.add(c)
    try:
        await ctx.db.flush()
    except IntegrityError:
        raise Conflict("Component already exists") from None
    await ctx.db.refresh(c)
    return {"id": c.id, "name": c.name, "is_customer_visible": c.is_customer_visible}


@projects.get("/{project_id}/components")
async def list_components(ctx: Ctx, project_id: UUID):
    ctx.principal.require("project.read")
    rows = (await ctx.db.execute(select(Component).where(Component.project_id == project_id)
                                 .order_by(Component.name))).scalars()       # RLS hides internal components
    return [{"id": c.id, "name": c.name} for c in rows]


@projects.get("/{project_id}/environments")
async def list_environments(ctx: Ctx, project_id: UUID):
    ctx.principal.require("ticket.read_internal")
    from sqlalchemy import text
    rows = (await ctx.db.execute(text("SELECT id, name, kind::text AS kind FROM environments "
                                      "WHERE project_id = :p ORDER BY name"), {"p": project_id})).mappings()
    return [dict(r) for r in rows]
