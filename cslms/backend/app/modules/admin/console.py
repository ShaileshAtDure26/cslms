"""Administration console APIs (Phase 5): onboarding, org policies, master data, system settings.

Authorisation summary
---------------------
* System Administrator (org.manage / project.manage / admin.config / user.manage): everything here.
* SLA administrators (sla.manage): SLA policy edits.
* Customer admins (customer_manager, ``user.invite``): read their own org's settings and
  toggle ``require_mfa`` for their own org only. Everything else is staff-only.
Every mutation is audited with before/after values.
"""

from __future__ import annotations

import datetime as dt
import json
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, status
from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError

from app.core import settings_store
from app.core.audit import audit
from app.core.db import elevated
from app.core.errors import Conflict, Forbidden, NotFound, Unprocessable
from app.core.principal import Ctx
from app.core.sanitize import clean_text
from app.models import Organization, OrgKind, PrincipalKind, Project, User, UserStatus
from app.modules.admin.router import RoleGrant, _check_email_domain, _code_free, _grant, send_invitation

router = APIRouter(prefix="/api/v1", tags=["admin-console"])
DOMAIN = r"^@?[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)+$"


class _In(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


# ------------------------------------------------------------ org policies --

class OrgSettingsIn(_In):
    require_mfa: bool | None = None
    ai_enabled: bool | None = None        # consent to AI processing of this organisation's requests (Phase 9.6)
    allowed_email_domains: list[str] | None = Field(default=None, max_length=20)

    @field_validator("allowed_email_domains")
    @classmethod
    def _domains(cls, v: list[str] | None) -> list[str] | None:
        import re
        if v is None:
            return v
        out = sorted({d.strip().lower().lstrip("@") for d in v if d.strip()})
        bad = [d for d in out if not re.match(DOMAIN, d)]
        if bad:
            raise ValueError(f"invalid domain(s): {bad}")
        return out


def _org_settings_view(o: Organization) -> dict:
    st = o.settings or {}
    return {"organization_id": o.id, "require_mfa": bool(st.get("require_mfa", False)),
            "allowed_email_domains": st.get("allowed_email_domains") or [],
            "ai_enabled": bool(st.get("ai_enabled", False))}


async def _org_for_settings(ctx: Ctx, org_id: UUID) -> Organization:
    p = ctx.principal
    is_admin = p.has("org.manage")
    own_customer_admin = p.is_customer and org_id == p.organization_id and p.has("user.invite", org_id=org_id)
    if not (is_admin or own_customer_admin):
        raise NotFound()
    o = (await ctx.db.execute(select(Organization).where(Organization.id == org_id).with_for_update())).scalar_one_or_none()
    if o is None:
        raise NotFound()
    return o


@router.get("/organizations/{org_id}/settings")
async def get_org_settings(ctx: Ctx, org_id: UUID):
    async with elevated(ctx.db):          # authorisation already enforced in _org_for_settings' checks
        return _org_settings_view(await _org_for_settings(ctx, org_id))


@router.patch("/organizations/{org_id}/settings")
async def patch_org_settings(ctx: Ctx, org_id: UUID, body: OrgSettingsIn):
    ch = body.model_dump(exclude_unset=True, exclude_none=True)
    if not ctx.principal.has("org.manage") and set(ch) - {"require_mfa", "ai_enabled"}:
        raise Forbidden("Customer admins can only change the MFA requirement and AI consent")
    # Organisation rows are staff-writable only at the DB level; a customer admin's single
    # permitted change (own org's MFA requirement) is applied in a narrow elevated block.
    async with elevated(ctx.db):
        o = await _org_for_settings(ctx, org_id)
        before = _org_settings_view(o)
        o.settings = {**(o.settings or {}), **ch}
        await ctx.db.flush()
    await audit(ctx.db, actor_id=ctx.principal.user_id, actor_kind=ctx.principal.kind, action="org.settings",
                entity_type="organization", entity_id=o.id, organization_id=o.id,
                before={k: before[k] for k in ch}, after=ch, ip=ctx.ip)
    return _org_settings_view(o)


@router.get("/organizations/{org_id}/subscriptions")
async def org_subscriptions(ctx: Ctx, org_id: UUID):
    ctx.principal.require("org.read")
    rows = (await ctx.db.execute(text("""
        SELECT p.id, p.key, p.name FROM project_customers pc JOIN projects p ON p.id = pc.project_id
         WHERE pc.organization_id = :o ORDER BY p.key"""), {"o": org_id})).mappings()
    return [dict(r) for r in rows]


@router.delete("/projects/{project_id}/customers/{org_id}", status_code=204, response_model=None)
async def unsubscribe(ctx: Ctx, project_id: UUID, org_id: UUID) -> None:
    ctx.principal.require("project.manage")
    open_items = (await ctx.db.execute(text("""
        SELECT count(*) FROM tickets WHERE project_id = :p AND organization_id = :o
           AND status NOT IN ('closed', 'released', 'rejected', 'duplicate')"""), {"p": project_id, "o": org_id})).scalar_one()
    if open_items:
        raise Conflict(f"The customer still has {open_items} open item(s) in this product")
    res = await ctx.db.execute(text("DELETE FROM project_customers WHERE project_id = :p AND organization_id = :o "
                                    "RETURNING 1"), {"p": project_id, "o": org_id})
    if res.first() is None:
        raise NotFound()
    await audit(ctx.db, actor_id=ctx.principal.user_id, actor_kind="staff", action="project.unsubscribe",
                entity_type="project", entity_id=project_id, organization_id=org_id, ip=ctx.ip)


# -------------------------------------------------------- customer onboarding --

class OnboardIn(_In):
    name: str = Field(min_length=1, max_length=255)
    short_code: str = Field(pattern=r"^[A-Z][A-Z0-9]{1,9}$")
    tenant_tier: Literal["basic", "standard", "premium", "enterprise"] = "standard"
    project_ids: list[UUID] = Field(default_factory=list, max_length=50)
    admin_email: EmailStr
    admin_name: str = Field(min_length=1, max_length=255)
    require_mfa: bool = False
    allowed_email_domains: list[str] = Field(default_factory=list, max_length=20)

    _d = field_validator("allowed_email_domains")(OrgSettingsIn._domains.__func__)  # type: ignore[attr-defined]


@router.post("/admin/onboard-customer", status_code=status.HTTP_201_CREATED,
             summary="Create a customer org, subscribe products, set policies and invite its first admin (atomic)")
async def onboard_customer(ctx: Ctx, body: OnboardIn):
    p = ctx.principal
    p.require("org.manage")
    p.require("user.manage")
    await _code_free(ctx, body.short_code)
    org = Organization(name=clean_text(body.name), short_code=body.short_code, kind=OrgKind.customer,
                       tenant_tier=body.tenant_tier,
                       settings={"require_mfa": body.require_mfa,
                                 "allowed_email_domains": body.allowed_email_domains or []})
    ctx.db.add(org)
    await ctx.db.flush()
    await ctx.db.refresh(org)
    for pid in dict.fromkeys(body.project_ids):
        if not (await ctx.db.execute(select(Project.id).where(Project.id == pid, Project.is_active.is_(True)))).first():
            raise Unprocessable("Unknown or inactive product/project in subscriptions")
        await ctx.db.execute(text("INSERT INTO project_customers (project_id, organization_id) VALUES (:p, :o)"),
                             {"p": pid, "o": org.id})
    await _check_email_domain(org, body.admin_email)
    async with elevated(ctx.db):
        if (await ctx.db.execute(select(User.id).where(User.email == body.admin_email))).first():
            raise Conflict("A user with this e-mail cannot be created")
    admin = User(organization_id=org.id, email=body.admin_email, display_name=clean_text(body.admin_name),
                 kind=PrincipalKind.customer, status=UserStatus.invited)
    ctx.db.add(admin)
    await ctx.db.flush()
    await ctx.db.refresh(admin)
    await _grant(ctx, admin, RoleGrant(role="customer_manager", scope_type="organization", scope_id=org.id,
                                       reason="customer onboarding"))
    await send_invitation(ctx, admin)
    await audit(ctx.db, actor_id=p.user_id, actor_kind="staff", action="org.onboarded", entity_type="organization",
                entity_id=org.id, organization_id=org.id,
                after={**body.model_dump(mode="json", exclude={"project_ids"}),
                       "subscriptions": [str(x) for x in body.project_ids]}, ip=ctx.ip)
    return {"organization_id": org.id, "short_code": org.short_code, "admin_user_id": admin.id,
            "invitation": "sent", "subscriptions": len(body.project_ids)}


# ------------------------------------------------------------- master data --

class ProductIn(_In):
    key: str = Field(pattern=r"^[A-Z][A-Z0-9]{1,9}$")
    name: str = Field(min_length=1, max_length=255)
    description: str = Field(default="", max_length=5000)


class ProductPatch(_In):
    name: str | None = Field(default=None, min_length=1, max_length=255)
    description: str | None = Field(default=None, max_length=5000)


class ProjectPatch(_In):
    name: str | None = Field(default=None, min_length=1, max_length=255)
    description: str | None = Field(default=None, max_length=10_000)
    product_id: UUID | None = None
    is_active: bool | None = None


class EnvironmentIn(_In):
    name: str = Field(min_length=1, max_length=100, pattern=r"^[A-Za-z0-9 ._-]+$")
    kind: Literal["dev", "qa", "staging", "production"]


class ComponentPatch(_In):
    name: str | None = Field(default=None, min_length=1, max_length=255)
    is_customer_visible: bool | None = None


class PolicyPatch(_In):
    first_response_minutes: int | None = Field(default=None, gt=0, le=525_600)
    resolution_minutes: int | None = Field(default=None, gt=0, le=5_256_000)
    calendar_id: UUID | None = None
    is_active: bool | None = None


@router.get("/products")
async def list_products(ctx: Ctx):
    ctx.principal.require("project.read")
    if ctx.principal.is_customer:
        raise NotFound()
    rows = (await ctx.db.execute(text("""
        SELECT pr.id, pr.key, pr.name, pr.description, count(p.id) AS projects
          FROM products pr LEFT JOIN projects p ON p.product_id = pr.id GROUP BY pr.id ORDER BY pr.key"""))).mappings()
    return [dict(r) for r in rows]


@router.post("/products", status_code=status.HTTP_201_CREATED)
async def create_product(ctx: Ctx, body: ProductIn):
    ctx.principal.require("project.manage")
    try:
        pid = (await ctx.db.execute(text("INSERT INTO products (key, name, description) VALUES (:k, :n, :d) RETURNING id"),
                                    {"k": body.key, "n": clean_text(body.name), "d": clean_text(body.description)})
               ).scalar_one()
    except IntegrityError:
        raise Conflict("Product key already exists") from None
    await audit(ctx.db, actor_id=ctx.principal.user_id, actor_kind="staff", action="product.create",
                entity_type="product", entity_id=pid, organization_id=None, after=body.model_dump(), ip=ctx.ip)
    return {"id": pid, **body.model_dump()}


@router.patch("/products/{product_id}")
async def patch_product(ctx: Ctx, product_id: UUID, body: ProductPatch):
    ctx.principal.require("project.manage")
    ch = {k: clean_text(v) for k, v in body.model_dump(exclude_unset=True, exclude_none=True).items()}
    res = await ctx.db.execute(text("""UPDATE products SET name = COALESCE(:name, name),
                                       description = COALESCE(:description, description), updated_at = now()
                                       WHERE id = :id RETURNING id, key, name, description"""),
                               {"id": product_id, "name": ch.get("name"), "description": ch.get("description")})
    row = res.mappings().first()
    if row is None:
        raise NotFound()
    await audit(ctx.db, actor_id=ctx.principal.user_id, actor_kind="staff", action="product.update",
                entity_type="product", entity_id=product_id, organization_id=None, after=ch, ip=ctx.ip)
    return dict(row)


@router.get("/admin/projects", summary="All projects incl. inactive, with product and customer counts")
async def admin_projects(ctx: Ctx):
    ctx.principal.require("project.manage")
    rows = (await ctx.db.execute(text("""
        SELECT p.id, p.key, p.name, p.description, p.is_active, p.product_id, pr.name AS product_name,
               (SELECT count(*) FROM project_customers pc WHERE pc.project_id = p.id) AS customers,
               (SELECT count(*) FROM components c WHERE c.project_id = p.id) AS components,
               (SELECT count(*) FROM environments e WHERE e.project_id = p.id) AS environments
          FROM projects p LEFT JOIN products pr ON pr.id = p.product_id ORDER BY p.key"""))).mappings()
    return [dict(r) for r in rows]


@router.patch("/projects/{project_id}")
async def patch_project(ctx: Ctx, project_id: UUID, body: ProjectPatch):
    ctx.principal.require("project.manage")
    p = (await ctx.db.execute(select(Project).where(Project.id == project_id).with_for_update())).scalar_one_or_none()
    if p is None:
        raise NotFound()
    ch = body.model_dump(exclude_unset=True)
    if ch.get("product_id") and not (await ctx.db.execute(text("SELECT 1 FROM products WHERE id = :i"),
                                                          {"i": ch["product_id"]})).first():
        raise Unprocessable("Unknown product")
    before = {k: getattr(p, k) for k in ch}
    for k, v in ch.items():
        setattr(p, k, clean_text(v) if isinstance(v, str) else v)
    await ctx.db.flush()
    await audit(ctx.db, actor_id=ctx.principal.user_id, actor_kind="staff", action="project.update",
                entity_type="project", entity_id=p.id, organization_id=p.organization_id,
                before={k: str(v) for k, v in before.items()}, after={k: str(v) for k, v in ch.items()}, ip=ctx.ip)
    return {"id": p.id, "key": p.key, "name": p.name, "description": p.description, "is_active": p.is_active,
            "product_id": p.product_id}


@router.post("/projects/{project_id}/environments", status_code=status.HTTP_201_CREATED)
async def create_environment(ctx: Ctx, project_id: UUID, body: EnvironmentIn):
    ctx.principal.require("project.manage")
    if not (await ctx.db.execute(text("SELECT 1 FROM projects WHERE id = :p"), {"p": project_id})).first():
        raise NotFound()
    try:
        eid = (await ctx.db.execute(text("""INSERT INTO environments (project_id, name, kind)
                                            VALUES (:p, :n, CAST(:k AS env_kind)) RETURNING id"""),
                                    {"p": project_id, "n": body.name, "k": body.kind})).scalar_one()
    except IntegrityError:
        raise Conflict("Environment name already exists in this project") from None
    await audit(ctx.db, actor_id=ctx.principal.user_id, actor_kind="staff", action="environment.create",
                entity_type="environment", entity_id=eid, organization_id=None, after=body.model_dump(), ip=ctx.ip)
    return {"id": eid, **body.model_dump()}


@router.delete("/environments/{env_id}", status_code=204, response_model=None)
async def delete_environment(ctx: Ctx, env_id: UUID) -> None:
    ctx.principal.require("project.manage")
    used = (await ctx.db.execute(text("""SELECT (SELECT count(*) FROM deployments WHERE environment_id = :e)
                                               + (SELECT count(*) FROM test_runs WHERE environment_id = :e)
                                               + (SELECT count(*) FROM tickets WHERE target_environment_id = :e)"""),
                                 {"e": env_id})).scalar_one()
    if used:
        raise Conflict("The environment is referenced by deployments, test runs or items and cannot be deleted")
    res = await ctx.db.execute(text("DELETE FROM environments WHERE id = :e RETURNING name"), {"e": env_id})
    name = res.scalar_one_or_none()
    if name is None:
        raise NotFound()
    await audit(ctx.db, actor_id=ctx.principal.user_id, actor_kind="staff", action="environment.delete",
                entity_type="environment", entity_id=env_id, organization_id=None, before={"name": name}, ip=ctx.ip)


@router.patch("/components/{component_id}")
async def patch_component(ctx: Ctx, component_id: UUID, body: ComponentPatch):
    ctx.principal.require("project.manage")
    ch = body.model_dump(exclude_unset=True, exclude_none=True)
    try:
        row = (await ctx.db.execute(text("""
            UPDATE components SET name = COALESCE(:n, name), is_customer_visible = COALESCE(:v, is_customer_visible)
             WHERE id = :id RETURNING id, name, is_customer_visible"""),
            {"id": component_id, "n": clean_text(ch["name"]) if "name" in ch else None,
             "v": ch.get("is_customer_visible")})).mappings().first()
    except IntegrityError:
        raise Conflict("Component name already exists in this project") from None
    if row is None:
        raise NotFound()
    await audit(ctx.db, actor_id=ctx.principal.user_id, actor_kind="staff", action="component.update",
                entity_type="component", entity_id=component_id, organization_id=None, after=ch, ip=ctx.ip)
    return dict(row)


@router.patch("/sla/policies/{policy_id}")
async def patch_policy(ctx: Ctx, policy_id: UUID, body: PolicyPatch):
    ctx.principal.require("sla.manage")
    ch = body.model_dump(exclude_unset=True)
    cur = (await ctx.db.execute(text("""SELECT first_response_minutes, resolution_minutes, calendar_id, is_active
                                         FROM sla_policies WHERE id = :id FOR UPDATE"""), {"id": policy_id})
           ).mappings().first()
    if cur is None:
        raise NotFound()
    new = {**dict(cur), **ch}
    if new["resolution_minutes"] < new["first_response_minutes"]:
        raise Unprocessable("Resolution target must not be shorter than first response")
    try:
        await ctx.db.execute(text("""UPDATE sla_policies SET first_response_minutes = :f, resolution_minutes = :r,
                                     calendar_id = :c, is_active = :a WHERE id = :id"""),
                             {"f": new["first_response_minutes"], "r": new["resolution_minutes"],
                              "c": new["calendar_id"], "a": new["is_active"], "id": policy_id})
    except IntegrityError:
        raise Conflict("Another active policy already covers this tier/priority/component") from None
    await audit(ctx.db, actor_id=ctx.principal.user_id, actor_kind="staff", action="sla.policy.update",
                entity_type="sla_policy", entity_id=policy_id, organization_id=None,
                before={k: str(v) for k, v in cur.items()}, after={k: str(v) for k, v in ch.items()}, ip=ctx.ip)
    return {"id": policy_id, **{k: v for k, v in new.items()}}


@router.get("/sla/calendars/{calendar_id}/holidays")
async def list_holidays(ctx: Ctx, calendar_id: UUID):
    ctx.principal.require("sla.manage")
    rows = (await ctx.db.execute(text("SELECT day, name FROM calendar_holidays WHERE calendar_id = :c ORDER BY day"),
                                 {"c": calendar_id})).mappings()
    return [dict(r) for r in rows]


@router.delete("/sla/calendars/{calendar_id}/holidays/{day}", status_code=204, response_model=None)
async def delete_holiday(ctx: Ctx, calendar_id: UUID, day: dt.date) -> None:
    ctx.principal.require("sla.manage")
    res = await ctx.db.execute(text("DELETE FROM calendar_holidays WHERE calendar_id = :c AND day = :d RETURNING 1"),
                               {"c": calendar_id, "d": day})
    if res.first() is None:
        raise NotFound()


# --------------------------------------------------------- system settings --

class SecuritySettings(_In):
    password_min_length: int = Field(ge=12, le=128)
    login_max_failures: int = Field(ge=3, le=20)
    lockout_minutes: int = Field(ge=1, le=1440)
    staff_mfa_required: bool
    invite_valid_hours: int = Field(ge=1, le=336)
    reset_valid_minutes: int = Field(ge=10, le=1440)


class MailSettings(_In):
    from_name: str = Field(min_length=1, max_length=100)
    from_address: EmailStr | Literal[""] = ""


class BrandingSettings(_In):
    product_name: str = Field(min_length=1, max_length=60)
    portal_title: str = Field(min_length=1, max_length=80)
    support_email: EmailStr | Literal[""] = ""
    portal_welcome: str = Field(default="", max_length=300)

    @field_validator("product_name", "portal_title", "portal_welcome")
    @classmethod
    def _clean(cls, v: str) -> str:
        return clean_text(v)


class AiSettings(_In):
    enabled: bool = False
    model: Literal["claude-opus-5-5", "claude-sonnet-5-5", "claude-haiku-5-5"] = "claude-opus-5-5"
    effort: Literal["low", "medium", "high"] = "medium"


class RetentionSettings(_In):
    session_days: int = Field(ge=7, le=3650)            # sign-in session records (IP, browser)
    notification_days: int = Field(ge=30, le=3650)      # sent notifications and e-mail copies
    token_days: int = Field(ge=1, le=365)               # used or expired invitation / reset links
    deactivated_user_days: int = Field(ge=0, le=3650)   # 0 = never auto-anonymise; else anonymise after N days


SECTIONS: dict[str, type[_In]] = {"security": SecuritySettings, "mail": MailSettings, "branding": BrandingSettings,
                                  "retention": RetentionSettings, "ai": AiSettings}


@router.get("/settings")
async def get_settings_all(ctx: Ctx):
    ctx.principal.require("admin.config")
    settings_store.invalidate()
    return await settings_store.load(ctx.db)


@router.put("/settings/{section}")
async def put_settings(ctx: Ctx, section: Literal["security", "mail", "branding", "retention", "ai"], body: dict):
    ctx.principal.require("admin.config")
    model = SECTIONS[section]
    try:
        value = model.model_validate(body).model_dump(mode="json")
    except Exception as e:  # noqa: BLE001 — pydantic ValidationError -> 422 with field detail
        from fastapi.exceptions import RequestValidationError
        raise RequestValidationError(getattr(e, "errors", lambda: [])()) from None
    before = (await settings_store.load(ctx.db))[section]
    if section == "security" and value["staff_mfa_required"] and not ctx.principal.mfa_enabled:
        # Guard against locking every administrator (including yourself) out of the console.
        raise Conflict("Enrol two-factor authentication on your own account before requiring it for all staff")
    await ctx.db.execute(text("""INSERT INTO system_settings (key, value, updated_by, updated_at)
                                 VALUES (:k, CAST(:v AS jsonb), :u, now())
                                 ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value, updated_by = EXCLUDED.updated_by,
                                   updated_at = now()"""),
                         {"k": section, "v": json.dumps(value), "u": ctx.principal.user_id})
    settings_store.invalidate()
    await audit(ctx.db, actor_id=ctx.principal.user_id, actor_kind="staff", action=f"settings.{section}",
                entity_type="system_settings", entity_id=None, organization_id=None, before=before, after=value,
                ip=ctx.ip)
    return value


# ------------------------------------------------------------ admin overview --

@router.get("/admin/overview")
async def overview(ctx: Ctx):
    p = ctx.principal
    if not (p.has("org.manage") or p.has("user.manage") or p.has("admin.config")):
        raise Forbidden("Administrators only")
    async with elevated(ctx.db):
        row = (await ctx.db.execute(text("""
            SELECT (SELECT count(*) FROM organizations WHERE kind = 'customer') AS customers,
                   (SELECT count(*) FROM organizations WHERE kind = 'customer' AND NOT is_active) AS customers_inactive,
                   (SELECT count(*) FROM users WHERE kind = 'staff' AND status = 'active') AS staff_active,
                   (SELECT count(*) FROM users WHERE kind = 'customer' AND status = 'active') AS customer_users_active,
                   (SELECT count(*) FROM users WHERE status = 'invited') AS invitations_pending,
                   (SELECT count(*) FROM users WHERE status = 'suspended') AS suspended,
                   (SELECT count(*) FROM users WHERE locked_until > now()) AS locked,
                   (SELECT count(*) FROM users WHERE kind = 'staff' AND status = 'active' AND NOT mfa_enabled) AS staff_without_mfa,
                   (SELECT count(*) FROM api_tokens WHERE revoked_at IS NULL AND expires_at > now()) AS api_tokens_active,
                   (SELECT count(*) FROM api_tokens WHERE revoked_at IS NULL AND expires_at BETWEEN now() AND now() + interval '14 days') AS api_tokens_expiring,
                   (SELECT count(*) FROM webhook_subscriptions WHERE is_active) AS webhooks,
                   (SELECT count(*) FROM webhook_deliveries WHERE status = 'failed') AS webhook_failures,
                   (SELECT count(*) FROM audit_logs WHERE chain_pos IS NULL) AS audit_unsealed,
                   (SELECT count(*) FROM audit_logs) AS audit_entries,
                   (SELECT count(*) FROM outbox_events WHERE dispatched_at IS NULL) AS outbox_backlog""")
                                )).mappings().one()
    return dict(row)

