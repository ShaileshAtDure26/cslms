"""Phase 5: administration console & self-service (invitations, resets, delegation, policies, master data)."""

from __future__ import annotations

import re
import uuid

import pyotp
import pytest

from tests.conftest import PASSWORD

pytestmark = pytest.mark.asyncio(loop_scope="session")
NEWPW = "Fresh-Passw0rd-2026"


async def _mail_link(owner, user_id, kind: str) -> str:
    """Render pending account e-mails (dispatcher only, before delivery) and pull the link."""
    from app.core.db import SYSTEM_CONTEXT, unit_of_work
    from app.modules.notifications.dispatcher import process_outbox
    for _ in range(50):
        async with unit_of_work(SYSTEM_CONTEXT) as db:
            if await process_outbox(db, batch=200) == 0:
                break
    body = await owner.fetchval("""SELECT body FROM notifications WHERE user_id = $1 AND purpose = $2
                                    ORDER BY created_at DESC LIMIT 1""", user_id, kind)
    assert body, f"no {kind} e-mail rendered"
    return re.search(r"#token=([A-Za-z0-9_\-]+)", body).group(1)


async def test_invitation_flow_single_use_and_redacted(client, h, world, owner):
    from app.core.db import SYSTEM_CONTEXT, unit_of_work
    from app.modules.notifications.delivery import deliver_emails
    r = await client.post("/api/v1/users", headers=h("admin"), json={
        "email": "invitee@acme.example.com", "display_name": "Ivy Invitee", "organization_id": str(world.org_a),
        "role": "customer_user"})
    assert r.status_code == 201 and r.json()["status"] == "invited"
    uid = uuid.UUID(r.json()["id"])
    # Cannot log in before accepting
    assert (await client.post("/api/v1/auth/login", json={"email": "invitee@acme.example.com",
                                                          "password": NEWPW})).status_code == 401
    token = await _mail_link(owner, uid, "invite")
    assert await owner.fetchval("SELECT count(*) FROM user_tokens WHERE user_id = $1 AND token_enc IS NOT NULL",
                                uid) == 0                       # encrypted copy destroyed once rendered
    info = (await client.post("/api/v1/auth/invite/inspect", json={"token": token})).json()
    assert info["email"] == "invitee@acme.example.com" and info["organization"] == "Acme Corp"
    weak = await client.post("/api/v1/auth/invite/accept", json={"token": token, "password": "short"})
    assert weak.status_code == 422
    ok = await client.post("/api/v1/auth/invite/accept", json={"token": token, "password": NEWPW})
    assert ok.status_code == 200 and ok.json()["status"] == "active"
    assert (await client.post("/api/v1/auth/invite/accept", json={"token": token, "password": NEWPW})).status_code == 422
    assert (await client.post("/api/v1/auth/login", json={"email": "invitee@acme.example.com",
                                                          "password": NEWPW})).status_code == 200
    # After delivery (no SMTP in tests -> suppressed) the link is redacted from the stored e-mail
    async with unit_of_work(SYSTEM_CONTEXT) as db:
        await deliver_emails(db, batch=500)
    body = await owner.fetchval("SELECT body FROM notifications WHERE user_id = $1 AND purpose = 'invite'", uid)
    assert "token=" not in body and "redacted" in body


async def test_password_reset_no_oracle_and_revokes_sessions(client, world, owner):
    a = await client.post("/api/v1/auth/password/forgot", json={"email": "nobody@nowhere.example.com"})
    b = await client.post("/api/v1/auth/password/forgot", json={"email": "amy@test.local"})
    assert a.status_code == b.status_code == 202 and a.json() == b.json()
    rt = (await client.post("/api/v1/auth/login", json={"email": "amy@test.local", "password": PASSWORD})).json()
    token = await _mail_link(owner, world.users["amy"], "password_reset")
    r = await client.post("/api/v1/auth/password/reset", json={"token": token, "password": NEWPW})
    assert r.status_code == 200
    assert (await client.post("/api/v1/auth/refresh", json={"refresh_token": rt["refresh_token"]})).status_code == 401
    assert (await client.post("/api/v1/auth/login", json={"email": "amy@test.local", "password": NEWPW})).status_code == 200
    # restore for other tests
    from app.core.security import hash_password
    await owner.execute("UPDATE users SET password_hash = $1 WHERE id = $2", hash_password(PASSWORD), world.users["amy"])


async def test_customer_admin_delegation_boundaries(client, h, world):
    r = await client.post("/api/v1/users", headers=h("andy_mgr"), json={
        "email": "co-admin@acme.example.com", "display_name": "Co Admin", "role": "customer_manager"})
    assert r.status_code == 201 and r.json()["status"] == "invited"
    coadmin = r.json()["id"]
    users = (await client.get("/api/v1/users", headers=h("andy_mgr"))).json()
    assert {u["organization_id"] for u in users} == {str(world.org_a)}
    assert any(u["id"] == coadmin and u["roles"] == ["customer_manager"] for u in users)
    # Detail + revoke a role inside own org
    det = (await client.get(f"/api/v1/users/{world.users['alice']}", headers=h("andy_mgr"))).json()
    assert det["organization_name"] == "Acme Corp" and det["grants"][0]["role"] == "customer_user"
    # Cannot act on staff or another tenant (indistinguishable from absent)
    for target in (world.users["agent"], world.users["bob"]):
        r = await client.post(f"/api/v1/users/{target}/status", headers=h("andy_mgr"),
                              json={"status": "suspended", "reason": "test"})
        assert r.status_code == 404
    # Cannot grant staff roles
    r = await client.post(f"/api/v1/users/{world.users['alice']}/roles", headers=h("andy_mgr"),
                          json={"role": "support_agent", "scope_type": "global", "reason": "escalate"})
    assert r.status_code == 403
    # Suspend an own-org user: their session dies immediately
    tok = (await client.post("/api/v1/auth/login", json={"email": "amy@test.local", "password": PASSWORD})).json()
    r = await client.post(f"/api/v1/users/{world.users['amy']}/status", headers=h("andy_mgr"),
                          json={"status": "suspended", "reason": "left the company"})
    assert r.status_code == 200
    assert (await client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {tok['access_token']}"})).status_code == 401
    assert (await client.post("/api/v1/auth/refresh", json={"refresh_token": tok["refresh_token"]})).status_code == 401
    r = await client.post(f"/api/v1/users/{world.users['amy']}/status", headers=h("andy_mgr"),
                          json={"status": "active", "reason": "returned"})
    assert r.status_code == 200
    # Role catalogue for a customer admin only lists customer roles
    cat = (await client.get("/api/v1/roles", headers=h("andy_mgr"))).json()
    assert {c["code"] for c in cat} == {"customer_user", "customer_manager"}


async def test_org_mfa_policy_and_domain_rules(client, h, world):
    r = await client.patch(f"/api/v1/organizations/{world.org_a}/settings", headers=h("andy_mgr"),
                           json={"allowed_email_domains": ["acme.example.com"]})
    assert r.status_code == 403                                  # domains are admin-only
    assert (await client.get(f"/api/v1/organizations/{world.org_b}/settings",
                             headers=h("andy_mgr"))).status_code == 404
    r = await client.patch(f"/api/v1/organizations/{world.org_a}/settings", headers=h("andy_mgr"),
                           json={"require_mfa": True})
    assert r.status_code == 200 and r.json()["require_mfa"] is True
    try:
        blocked = await client.get("/api/v1/tickets", headers=h("alice"))
        assert blocked.status_code == 403 and blocked.json()["type"] == "urn:cslms:problem:mfa-enrolment-required"
        me = (await client.get("/api/v1/auth/me", headers=h("alice"))).json()
        assert me["mfa_required"] is True and me["mfa_enabled"] is False
        assert (await client.get("/api/v1/tickets", headers=h("bob"))).status_code == 200   # other tenant unaffected
        # Enrolment is allowed and lifts the block
        setup = (await client.post("/api/v1/auth/mfa/setup", headers=h("alice"))).json()
        assert (await client.post("/api/v1/auth/mfa/verify", headers=h("alice"),
                                  json={"code": pyotp.TOTP(setup["secret"]).now()})).status_code == 200
        assert (await client.get("/api/v1/tickets", headers=h("alice"))).status_code == 200
    finally:
        await client.patch(f"/api/v1/organizations/{world.org_a}/settings", headers=h("admin"),
                           json={"require_mfa": False})
        # admin MFA reset (lost device) — also restores the fixture user
        r = await client.post(f"/api/v1/users/{world.users['alice']}/mfa-reset", headers=h("admin"))
        assert r.status_code == 200 and r.json()["mfa_enabled"] is False
    # Allowed e-mail domains (admin)
    await client.patch(f"/api/v1/organizations/{world.org_b}/settings", headers=h("admin"),
                       json={"allowed_email_domains": ["globex.example.com"]})
    try:
        bad = await client.post("/api/v1/users", headers=h("admin"), json={
            "email": "intruder@gmail.example.org", "display_name": "X", "organization_id": str(world.org_b)})
        assert bad.status_code == 422 and "domain" in bad.json()["detail"]
    finally:
        await client.patch(f"/api/v1/organizations/{world.org_b}/settings", headers=h("admin"),
                           json={"allowed_email_domains": []})


async def test_customer_onboarding_is_atomic_and_admin_only(client, h, world, owner):
    body = {"name": "Initrode", "short_code": "INTR", "tenant_tier": "premium", "project_ids": [str(world.project)],
            "admin_email": "boss@initrode.example.com", "admin_name": "Bill Boss", "require_mfa": True,
            "allowed_email_domains": ["initrode.example.com"]}
    assert (await client.post("/api/v1/admin/onboard-customer", headers=h("agent"), json=body)).status_code == 403
    r = await client.post("/api/v1/admin/onboard-customer", headers=h("admin"), json=body)
    assert r.status_code == 201, r.text
    oid = r.json()["organization_id"]
    subs = (await client.get(f"/api/v1/organizations/{oid}/subscriptions", headers=h("admin"))).json()
    assert [s["key"] for s in subs] == ["CORE"]
    st = (await client.get(f"/api/v1/organizations/{oid}/settings", headers=h("admin"))).json()
    assert st["require_mfa"] is True and st["allowed_email_domains"] == ["initrode.example.com"]
    admin_row = await owner.fetchrow("""SELECT u.status::text AS status, ur.role_code FROM users u
                                         JOIN user_roles ur ON ur.user_id = u.id WHERE u.email = 'boss@initrode.example.com'""")
    assert admin_row["status"] == "invited" and admin_row["role_code"] == "customer_manager"
    # Duplicate code -> nothing half-created
    dup = await client.post("/api/v1/admin/onboard-customer", headers=h("admin"),
                            json={**body, "admin_email": "other@initrode.example.com"})
    assert dup.status_code == 409
    assert await owner.fetchval("SELECT count(*) FROM users WHERE email = 'other@initrode.example.com'") == 0
    # Admin-domain rule applies to the first admin too
    bad = await client.post("/api/v1/admin/onboard-customer", headers=h("admin"),
                            json={**body, "short_code": "INTX", "admin_email": "x@elsewhere.example.com"})
    assert bad.status_code == 422
    assert await owner.fetchval("SELECT count(*) FROM organizations WHERE short_code = 'INTX'") == 0


async def test_master_data_management(client, h, world):
    r = await client.post("/api/v1/products", headers=h("admin"), json={"key": "PAYR", "name": "Payroll Suite"})
    assert r.status_code == 201
    assert (await client.post("/api/v1/products", headers=h("agent"), json={"key": "XX", "name": "x"})).status_code == 403
    pid = r.json()["id"]
    assert (await client.patch(f"/api/v1/products/{pid}", headers=h("admin"),
                               json={"name": "Payroll Suite 2"})).json()["name"] == "Payroll Suite 2"
    r = await client.patch(f"/api/v1/projects/{world.project}", headers=h("admin"), json={"product_id": pid})
    assert r.status_code == 200 and r.json()["product_id"] == pid
    env = await client.post(f"/api/v1/projects/{world.project}/environments", headers=h("admin"),
                            json={"name": "uat", "kind": "staging"})
    assert env.status_code == 201
    assert (await client.delete(f"/api/v1/environments/{env.json()['id']}", headers=h("admin"))).status_code == 204
    assert (await client.delete(f"/api/v1/environments/{world.qa_env}", headers=h("admin"))).status_code == 409  # in use
    comp = (await client.post(f"/api/v1/projects/{world.project}/components", headers=h("admin"),
                              json={"name": "Payroll export"})).json()
    r = await client.patch(f"/api/v1/components/{comp['id']}", headers=h("admin"), json={"is_customer_visible": False})
    assert r.json()["is_customer_visible"] is False
    assert all(c["id"] != comp["id"] for c in
               (await client.get(f"/api/v1/projects/{world.project}/components", headers=h("alice"))).json())
    projects = (await client.get("/api/v1/admin/projects", headers=h("admin"))).json()
    assert any(p["key"] == "CORE" and p["product_name"] == "Payroll Suite 2" for p in projects)


async def test_system_settings_validation_enforcement_and_audit(client, h, owner):
    cur = (await client.get("/api/v1/settings", headers=h("admin"))).json()
    assert cur["security"]["password_min_length"] >= 12
    assert (await client.get("/api/v1/settings", headers=h("agent"))).status_code == 403
    bad = await client.put("/api/v1/settings/security", headers=h("admin"), json={**cur["security"], "password_min_length": 8})
    assert bad.status_code == 422                                  # policy may only be tightened
    r = await client.put("/api/v1/settings/branding", headers=h("admin"),
                         json={**cur["branding"], "product_name": "Acme Service Hub <b>"})
    assert r.status_code == 200 and "<b>" not in r.json()["product_name"]
    assert (await client.get("/api/v1/auth/branding")).json()["product_name"] == "Acme Service Hub"
    # Lock-out guard: an admin without MFA cannot require MFA for all staff
    r = await client.put("/api/v1/settings/security", headers=h("admin"), json={**cur["security"], "staff_mfa_required": True})
    assert r.status_code == 409 and "Enrol" in r.json()["detail"]
    # Enforcement: with the policy on, staff without MFA are limited to enrolment (customers unaffected)
    from app.core import settings_store
    await owner.execute("""UPDATE system_settings SET value = jsonb_set(value, '{staff_mfa_required}', 'true')
                           WHERE key = 'security'""")
    settings_store.invalidate()
    try:
        r = await client.get("/api/v1/tickets", headers=h("agent"))
        assert r.status_code == 403 and r.json()["type"] == "urn:cslms:problem:mfa-enrolment-required"
        assert (await client.get("/api/v1/auth/me", headers=h("agent"))).status_code == 200
        assert (await client.get("/api/v1/tickets", headers=h("bob"))).status_code == 200
    finally:
        await owner.execute("""UPDATE system_settings SET value = jsonb_set(value, '{staff_mfa_required}', 'false')
                               WHERE key = 'security'""")
        settings_store.invalidate()
        await client.put("/api/v1/settings/branding", headers=h("admin"), json=cur["branding"])
    logs = (await client.get("/api/v1/audit-logs?action=settings.branding", headers=h("auditor"))).json()
    assert logs and logs[0]["after"] is not None


async def test_admin_overview(client, h):
    o = (await client.get("/api/v1/admin/overview", headers=h("admin"))).json()
    assert o["customers"] >= 2 and o["staff_active"] >= 10 and "invitations_pending" in o and o["audit_unsealed"] >= 0
    assert (await client.get("/api/v1/admin/overview", headers=h("alice"))).status_code == 403
