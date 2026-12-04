"""Authenticated principal resolution + per-request DB session (AUTH-02, SEC-02).

The JWT only *identifies* the caller. Status, tenant and role grants are
re-read from the database on every request (in a system-context lookup), so a
suspension or role revocation is effective on the next request and a forged
or stale claim can never widen access. ``organization_id`` is never taken from
client input.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Annotated
from uuid import UUID

import jwt
from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import SYSTEM_CONTEXT, DbContext, bind_context, get_sessionmaker
from app.core.errors import Forbidden, MfaEnrolmentRequired, NotFound, Unauthorized
from app.core.rbac import ROLES
from app.core.security import decode_access_token


@dataclass(frozen=True)
class Grant:
    role: str
    scope_type: str          # global | organization | project
    scope_id: UUID | None


@dataclass
class Principal:
    user_id: UUID
    organization_id: UUID
    kind: str                # customer | staff | service
    email: str
    display_name: str
    grants: list[Grant] = field(default_factory=list)
    internal_org_id: UUID | None = None
    organization_name: str = ""
    mfa_enabled: bool = False
    mfa_required: bool = False      # org policy (customers) or system policy (staff)
    # Derived
    project_org_ids: set[UUID] = field(default_factory=set)   # orgs reachable via project grants
    project_customer_map: dict[UUID, set[UUID]] = field(default_factory=dict)

    @property
    def is_customer(self) -> bool:
        return self.kind == "customer"

    @property
    def is_staff(self) -> bool:
        return self.kind in ("staff", "service")

    @property
    def roles(self) -> set[str]:
        return {g.role for g in self.grants}

    @property
    def has_global_scope(self) -> bool:
        return any(g.scope_type == "global" for g in self.grants)

    @property
    def project_ids(self) -> set[UUID] | None:
        """Projects a non-global staff member may touch; ``None`` = unrestricted."""
        if self.is_customer or self.has_global_scope:
            return None
        if any(g.scope_type == "organization" for g in self.grants):
            return None  # org-scoped staff: restricted by tenant, not project
        return {g.scope_id for g in self.grants if g.scope_type == "project" and g.scope_id}

    def _grant_covers(self, g: Grant, org_id: UUID | None, project_id: UUID | None) -> bool:
        if g.scope_type == "global":
            return True
        if g.scope_type == "organization":
            return org_id is None or g.scope_id == org_id
        if g.scope_type == "project":
            return project_id is None or g.scope_id == project_id
        return False

    def roles_for(self, org_id: UUID | None = None, project_id: UUID | None = None) -> set[str]:
        return {g.role for g in self.grants if self._grant_covers(g, org_id, project_id)}

    def has(self, permission: str, *, org_id: UUID | None = None, project_id: UUID | None = None) -> bool:
        """Default-deny permission check, honouring grant scope."""
        return any(permission in ROLES[r].permissions for r in self.roles_for(org_id, project_id) if r in ROLES)

    def require(self, permission: str, *, org_id: UUID | None = None, project_id: UUID | None = None,
                hide: bool = False) -> None:
        if not self.has(permission, org_id=org_id, project_id=project_id):
            # hide=True: object-level denial must look like absence (AUTH-03)
            raise NotFound() if hide else Forbidden(f"Missing permission: {permission}")

    def db_context(self) -> DbContext:
        if self.is_customer:
            return DbContext("customer", user_id=self.user_id, tenant_id=self.organization_id)
        if self.has_global_scope:
            return DbContext("staff", user_id=self.user_id, staff_scope="*")
        # Least privilege: explicit org grants + customers of granted projects + internal org.
        # A staff user with no grants sees only the internal org (no customer data).
        orgs = {g.scope_id for g in self.grants if g.scope_type == "organization" and g.scope_id}
        orgs |= self.project_org_ids
        if self.internal_org_id:
            orgs.add(self.internal_org_id)
        return DbContext("staff", user_id=self.user_id, staff_scope=",".join(sorted(str(o) for o in orgs)))


_bearer = HTTPBearer(auto_error=False)
MFA_ENROLMENT_PATHS = frozenset({"/api/v1/auth/me", "/api/v1/auth/mfa/setup", "/api/v1/auth/mfa/verify",
                                 "/api/v1/auth/logout", "/api/v1/notifications"})

_LOAD_USER = text("""
    SELECT u.id, u.organization_id, u.kind::text AS kind, u.status::text AS status, u.email, u.display_name,
           u.mfa_enabled, o.name AS org_name, COALESCE((o.settings->>'require_mfa')::boolean, false) AS org_mfa,
           o.is_active AS org_active,
           EXISTS (SELECT 1 FROM identity_providers i WHERE i.organization_id = o.id
                    AND i.is_enabled AND i.enforce_sso) AS org_sso,
           (SELECT id FROM organizations WHERE kind = 'internal') AS internal_org_id
      FROM users u JOIN organizations o ON o.id = u.organization_id
     WHERE u.id = :uid
""")
_LOAD_GRANTS = text("""
    SELECT role_code, scope_type::text AS scope_type, scope_id FROM user_roles
     WHERE user_id = :uid AND valid_from <= now() AND (valid_to IS NULL OR valid_to > now())
""")
_PROJECT_ORGS = text("""
    SELECT project_id, organization_id FROM project_customers WHERE project_id = ANY(:pids)
""")


async def load_principal(session: AsyncSession, user_id: UUID, token_org: UUID | None = None) -> Principal:
    """Load a principal in SYSTEM context. Caller must re-bind afterwards."""
    await bind_context(session, SYSTEM_CONTEXT)
    row = (await session.execute(_LOAD_USER, {"uid": user_id})).mappings().first()
    if row is None or row["status"] != "active" or not row["org_active"]:
        raise Unauthorized("Invalid or expired credentials")
    if token_org is not None and row["organization_id"] != token_org:
        raise Unauthorized("Invalid or expired credentials")
    grants = [Grant(r["role_code"], r["scope_type"], r["scope_id"])
              for r in (await session.execute(_LOAD_GRANTS, {"uid": user_id})).mappings()]
    # Defence: a customer may only ever hold customer roles in its own org (AUTH-01).
    if row["kind"] == "customer":
        grants = [g for g in grants if g.role in ROLES and ROLES[g.role].principal_kind == "customer"
                  and g.scope_type == "organization" and g.scope_id == row["organization_id"]]
    else:
        grants = [g for g in grants if g.role in ROLES and ROLES[g.role].principal_kind == "staff"]
    p = Principal(user_id=row["id"], organization_id=row["organization_id"], kind=row["kind"],
                  email=row["email"], display_name=row["display_name"], grants=grants,
                  internal_org_id=row["internal_org_id"], organization_name=row["org_name"],
                  mfa_enabled=row["mfa_enabled"])
    if p.kind == "customer":
        p.mfa_required = bool(row["org_mfa"])
    elif p.kind == "staff":
        from app.core.settings_store import section
        p.mfa_required = bool((await section(session, "security"))["staff_mfa_required"])
    if row["org_sso"]:
        # Passwords are disabled for this org: authentication strength (incl. MFA) is the IdP's policy.
        p.mfa_required = False
    pids = [g.scope_id for g in grants if g.scope_type == "project" and g.scope_id]
    if pids and p.is_staff:
        for r in (await session.execute(_PROJECT_ORGS, {"pids": pids})).mappings():
            p.project_customer_map.setdefault(r["project_id"], set()).add(r["organization_id"])
            p.project_org_ids.add(r["organization_id"])
    return p


@dataclass
class RequestContext:
    principal: Principal
    db: AsyncSession
    ip: str | None


async def get_ctx(request: Request,
                  creds: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)]
                  ) -> AsyncIterator[RequestContext]:
    if creds is None or creds.scheme.lower() != "bearer":
        raise Unauthorized("Authentication required")
    if creds.credentials.startswith("cslms_pat_"):
        # CI/CD personal access token for a service account (hash lookup, system context).
        from app.modules.admin.service_accounts import user_for_token
        async with get_sessionmaker()() as session:
            async with session.begin():
                await bind_context(session, SYSTEM_CONTEXT)
                uid = await user_for_token(session, creds.credentials)
                if uid is None:
                    raise Unauthorized("Invalid or expired credentials")
                principal = await load_principal(session, uid)
                await bind_context(session, principal.db_context())
                yield RequestContext(principal=principal, db=session,
                                     ip=request.client.host if request.client else None)
        return
    try:
        claims = decode_access_token(creds.credentials)
        user_id, token_org = UUID(claims["sub"]), UUID(claims["org"])
    except (jwt.PyJWTError, ValueError, KeyError):
        raise Unauthorized("Invalid or expired credentials") from None

    async with get_sessionmaker()() as session:
        async with session.begin():
            principal = await load_principal(session, user_id, token_org)
            # Policy says MFA is mandatory and the user has none yet: only enrolment endpoints are open.
            if principal.mfa_required and not principal.mfa_enabled and request.url.path not in MFA_ENROLMENT_PATHS:
                raise MfaEnrolmentRequired("Your organization requires two-factor authentication. Enrol to continue.")
            await bind_context(session, principal.db_context())
            ip = request.client.host if request.client else None
            yield RequestContext(principal=principal, db=session, ip=ip)


Ctx = Annotated[RequestContext, Depends(get_ctx)]


def utcnow() -> dt.datetime:
    return dt.datetime.now(dt.UTC)
