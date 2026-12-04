"""Operational CLI.

    python -m app.cli bootstrap --org-name "Acme Software" --org-code VEND \
        --admin-email admin@example.com --admin-name "Platform Admin"
    (password read from CSLMS_BOOTSTRAP_PASSWORD or prompted)

    python -m app.cli verify-audit
"""

from __future__ import annotations

import argparse
import asyncio
import getpass
import os
import sys

from sqlalchemy import select

from app.core.audit import audit, verify_chain
from app.core.db import SYSTEM_CONTEXT, dispose_engine, unit_of_work
from app.core.security import hash_password, validate_password_policy
from app.models import Organization, OrgKind, PrincipalKind, ScopeType, User, UserRole


async def bootstrap(org_name: str, org_code: str, email: str, name: str, password: str) -> None:
    async with unit_of_work(SYSTEM_CONTEXT) as db:
        existing = (await db.execute(select(Organization).where(Organization.kind == OrgKind.internal))).scalar_one_or_none()
        if existing:
            print(f"Already bootstrapped (internal org {existing.short_code}); nothing to do.")
            return
        org = Organization(name=org_name, short_code=org_code, kind=OrgKind.internal, tenant_tier="internal")
        db.add(org)
        await db.flush()
        admin = User(organization_id=org.id, email=email, display_name=name, kind=PrincipalKind.staff,
                     password_hash=hash_password(password))
        db.add(admin)
        await db.flush()
        db.add(UserRole(user_id=admin.id, role_code="system_admin", scope_type=ScopeType.global_))
        await audit(db, actor_id=None, actor_kind="system", action="platform.bootstrap", entity_type="organization",
                    entity_id=org.id, organization_id=org.id, after={"admin": email, "org_code": org_code})
    print(f"Bootstrapped internal org {org_code} and system admin {email}.")


DEMO_USERS = [
    # (email local part, display name, org, role)
    ("agent", "Sam Support", "internal", "support_agent"),
    ("lead", "Lee Support-Manager", "internal", "support_manager"),
    ("dev", "Dana Developer", "internal", "software_engineer"),
    ("qa", "Quinn QA", "internal", "qa_engineer"),
    ("eng", "Erin Engineering-Lead", "internal", "engineering_lead"),
    ("arch", "Ari Architect", "internal", "solution_architect"),
    ("ccb", "Casey CCB", "internal", "ccb_approver"),
    ("director", "Drew Director", "internal", "engineering_director"),
    ("alice", "Alice Customer", "ACME", "customer_user"),
    ("andy", "Andy Customer-Manager", "ACME", "customer_manager"),
]


async def seed_demo(password: str) -> None:
    """Idempotent demo data: one customer org, a project, staff + customer users, SLA policies."""
    from sqlalchemy import text
    async with unit_of_work(SYSTEM_CONTEXT) as db:
        internal = (await db.execute(select(Organization).where(Organization.kind == OrgKind.internal))).scalar_one_or_none()
        if internal is None:
            raise SystemExit("Run `bootstrap` first.")
        domain = "demo.example.com"
        acme = (await db.execute(select(Organization).where(Organization.short_code == "ACME"))).scalar_one_or_none()
        if acme is None:
            acme = Organization(name="Acme Corp (demo)", short_code="ACME", kind=OrgKind.customer, tenant_tier="standard")
            db.add(acme)
            await db.flush()
        pid = (await db.execute(text("SELECT id FROM projects WHERE key = 'CORE'"))).scalar_one_or_none()
        if pid is None:
            pid = (await db.execute(text("INSERT INTO projects (organization_id, key, name, description) VALUES "
                                         "(:o, 'CORE', 'Core Platform', 'Demo product') RETURNING id"),
                                    {"o": internal.id})).scalar_one()
            await db.execute(text("INSERT INTO components (project_id, name) VALUES (:p, 'Billing'), (:p, 'Reporting'), "
                                  "(:p, 'Login & SSO')"), {"p": pid})
            await db.execute(text("INSERT INTO environments (project_id, name, kind) VALUES (:p, 'qa-1', 'qa'), "
                                  "(:p, 'production', 'production')"), {"p": pid})
        await db.execute(text("INSERT INTO project_customers (project_id, organization_id) VALUES (:p, :o) "
                              "ON CONFLICT DO NOTHING"), {"p": pid, "o": acme.id})
        cal = (await db.execute(text("SELECT id FROM business_calendars ORDER BY name LIMIT 1"))).scalar_one()
        for pri, fr, res in (("p1", 30, 240), ("p2", 60, 480), ("p3", 240, 1440), ("p4", 480, 2880)):
            await db.execute(text("""
                INSERT INTO sla_policies (name, tenant_tier, priority, first_response_minutes, resolution_minutes,
                                          calendar_id)
                SELECT :n, 'standard', CAST(:p AS priority_level), :fr, :res, :cal
                 WHERE NOT EXISTS (SELECT 1 FROM sla_policies WHERE tenant_tier = 'standard'
                                   AND priority = CAST(:p AS priority_level) AND is_active)"""),
                {"n": f"Standard {pri.upper()}", "p": pri, "fr": fr, "res": res, "cal": cal})
        pw = hash_password(password)
        for local, name, org_code, role in DEMO_USERS:
            email = f"{local}@{domain}"
            if (await db.execute(select(User.id).where(User.email == email))).first():
                continue
            org = internal if org_code == "internal" else acme
            kind = PrincipalKind.staff if org_code == "internal" else PrincipalKind.customer
            u = User(organization_id=org.id, email=email, display_name=name, kind=kind, password_hash=pw)
            db.add(u)
            await db.flush()
            if kind == PrincipalKind.staff:
                db.add(UserRole(user_id=u.id, role_code=role, scope_type=ScopeType.global_))
            else:
                db.add(UserRole(user_id=u.id, role_code=role, scope_type=ScopeType.organization, scope_id=acme.id))
        await audit(db, actor_id=None, actor_kind="system", action="platform.seed_demo", entity_type="organization",
                    entity_id=acme.id, organization_id=acme.id)
    print("Demo data ready. Users (all share the given password):")
    for local, _name, org_code, role in DEMO_USERS:
        print(f"  {local}@demo.example.com  {role:<18} {'workspace' if org_code == 'internal' else 'portal'}")


async def _anchor() -> int:
    """Tamper-evidence anchor for backups: last audit sequence + hash (store it apart from the database)."""
    from sqlalchemy import text

    from app.core.audit import seal
    async with unit_of_work(SYSTEM_CONTEXT) as db:
        await seal(db)
        row = (await db.execute(text("SELECT chain_pos, row_hash, created_at FROM audit_logs "
                                     "WHERE chain_pos IS NOT NULL ORDER BY chain_pos DESC LIMIT 1"))).first()
        total = (await db.execute(text("SELECT count(*) FROM audit_logs"))).scalar_one()
    import json
    print(json.dumps({"last_seq": row[0] if row else 0, "last_hash": row[1] if row else None,
                      "at": row[2].isoformat() if row else None, "entries": total}))
    return 0


async def _verify() -> int:
    async with unit_of_work(SYSTEM_CONTEXT) as db:
        result = await verify_chain(db)
    print(result)
    return 0 if result["intact"] else 2


def main() -> None:
    ap = argparse.ArgumentParser(prog="cslms")
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("bootstrap")
    b.add_argument("--org-name", required=True)
    b.add_argument("--org-code", required=True)
    b.add_argument("--admin-email", required=True)
    b.add_argument("--admin-name", required=True)
    sub.add_parser("verify-audit")
    sub.add_parser("audit-anchor")
    sub.add_parser("seed-demo", help="demo org/users/SLA policies (refused in production)")
    args = ap.parse_args()

    async def run() -> int:
        try:
            if args.cmd == "bootstrap":
                pw = os.environ.get("CSLMS_BOOTSTRAP_PASSWORD") or getpass.getpass("Admin password: ")
                validate_password_policy(pw)
                await bootstrap(args.org_name, args.org_code, args.admin_email, args.admin_name, pw)
                return 0
            if args.cmd == "seed-demo":
                from app.core.config import get_settings
                if get_settings().is_production and os.environ.get("CSLMS_ALLOW_DEMO") != "1":
                    print("Refusing to seed demo data in production (set CSLMS_ALLOW_DEMO=1 to override).")
                    return 3
                pw = os.environ.get("CSLMS_DEMO_PASSWORD") or getpass.getpass("Demo users' password: ")
                validate_password_policy(pw)
                await seed_demo(pw)
                return 0
            if args.cmd == "audit-anchor":
                return await _anchor()
            return await _verify()
        finally:
            await dispose_engine()

    sys.exit(asyncio.run(run()))


if __name__ == "__main__":
    main()
