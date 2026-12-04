"""Authentication, session security, admin RBAC and the immutable audit trail."""

from __future__ import annotations

import asyncpg
import pyotp
import pytest

from tests.conftest import PASSWORD

pytestmark = pytest.mark.asyncio(loop_scope="session")


async def _login(client, email, password=PASSWORD, **kw):
    return await client.post("/api/v1/auth/login", json={"email": email, "password": password, **kw})


async def test_login_generic_errors_and_lockout(client, world, owner):
    unknown = await _login(client, "nobody@test.local", "x")
    wrong = await _login(client, "amy@test.local", "wrong-password")
    assert unknown.status_code == wrong.status_code == 401
    assert unknown.json()["detail"] == wrong.json()["detail"]
    for _ in range(4):
        await _login(client, "amy@test.local", "wrong-password")
    # 5th failure locks: even the correct password is now refused
    assert (await _login(client, "amy@test.local")).status_code == 401
    await owner.execute("UPDATE users SET locked_until = NULL, failed_logins = 0 WHERE email = 'amy@test.local'")
    assert (await _login(client, "amy@test.local")).status_code == 200


async def test_refresh_rotation_and_reuse_detection(client, world):
    r = (await _login(client, "bob@test.local")).json()
    r2 = await client.post("/api/v1/auth/refresh", json={"refresh_token": r["refresh_token"]})
    assert r2.status_code == 200
    new_rt = r2.json()["refresh_token"]
    # Replaying the OLD token = theft signal: rejected and the whole family revoked
    assert (await client.post("/api/v1/auth/refresh", json={"refresh_token": r["refresh_token"]})).status_code == 401
    assert (await client.post("/api/v1/auth/refresh", json={"refresh_token": new_rt})).status_code == 401


async def test_suspension_is_immediate(client, h, world, owner):
    tok = (await _login(client, "bea_mgr@test.local")).json()["access_token"]
    hdr = {"Authorization": f"Bearer {tok}"}
    assert (await client.get("/api/v1/auth/me", headers=hdr)).status_code == 200
    r = await client.post(f"/api/v1/users/{world.users['bea_mgr']}/status",
                          json={"status": "suspended", "reason": "offboarding"}, headers=h("admin"))
    assert r.status_code == 200
    assert (await client.get("/api/v1/auth/me", headers=hdr)).status_code == 401
    await owner.execute("UPDATE users SET status = 'active' WHERE id = $1", world.users["bea_mgr"])


async def test_mfa_enrolment_and_enforcement(client, world):
    tok = (await _login(client, "relmgr@test.local")).json()["access_token"]
    hdr = {"Authorization": f"Bearer {tok}"}
    setup = (await client.post("/api/v1/auth/mfa/setup", headers=hdr)).json()
    assert (await client.post("/api/v1/auth/mfa/verify", json={"code": "000000"}, headers=hdr)).status_code == 422
    code = pyotp.TOTP(setup["secret"]).now()
    assert (await client.post("/api/v1/auth/mfa/verify", json={"code": code}, headers=hdr)).status_code == 200
    assert (await _login(client, "relmgr@test.local")).status_code == 401              # code now required
    assert (await _login(client, "relmgr@test.local", totp_code=pyotp.TOTP(setup["secret"]).now())).status_code == 200


async def test_me_reports_roles_and_permissions(client, h):
    me = (await client.get("/api/v1/auth/me", headers=h("andy_mgr"))).json()
    assert me["kind"] == "customer" and "ticket.read_org" in me["permissions"]
    assert "ticket.read_internal" not in me["permissions"]


async def test_admin_org_user_project_and_grant_rules(client, h, world):
    r = await client.post("/api/v1/organizations", json={"name": "Initech", "short_code": "INIT"}, headers=h("admin"))
    assert r.status_code == 201
    org = r.json()
    # Codes share a namespace with project keys (ticket prefixes)
    assert (await client.post("/api/v1/organizations", json={"name": "Dup", "short_code": "CORE"},
                              headers=h("admin"))).status_code == 409
    assert (await client.post("/api/v1/organizations", json={"name": "x", "short_code": "XX"},
                              headers=h("agent"))).status_code == 403
    u = await client.post("/api/v1/users", json={"email": "peter@initech.example.com", "display_name": "Peter",
                                                 "password": "Tps-Reports-2026", "organization_id": org["id"],
                                                 "role": "customer_manager"}, headers=h("admin"))
    assert u.status_code == 201 and u.json()["kind"] == "customer"
    # Customer users cannot receive staff roles
    r = await client.post(f"/api/v1/users/{u.json()['id']}/roles",
                          json={"role": "support_agent", "scope_type": "global", "reason": "test"}, headers=h("admin"))
    assert r.status_code == 422
    # Nobody can grant themselves roles
    r = await client.post(f"/api/v1/users/{world.users['admin']}/roles",
                          json={"role": "auditor", "scope_type": "global", "reason": "self-escalation"}, headers=h("admin"))
    assert r.status_code == 403
    # Customer admins add end-users or other admins, but only customer roles and only in their own org
    r = await client.post("/api/v1/users", json={"email": "x@acme.example.com", "display_name": "X",
                                                 "password": "Acme-Password-1", "role": "support_agent"},
                          headers=h("andy_mgr"))
    assert r.status_code == 403
    r = await client.post("/api/v1/users", json={"email": "y@acme.example.com", "display_name": "Y",
                                                 "password": "Acme-Password-1", "organization_id": str(world.org_b)},
                          headers=h("andy_mgr"))
    assert r.status_code == 403
    r = await client.post("/api/v1/users", json={"email": "new@acme.example.com", "display_name": "New",
                                                 "password": "Acme-Password-1"}, headers=h("andy_mgr"))
    assert r.status_code == 201
    # Customers can only list projects they are subscribed to
    projs = (await client.get("/api/v1/projects", headers=h("alice"))).json()
    assert [p["key"] for p in projs] == ["CORE"]


async def test_audit_trail_is_append_only_and_verifiable(client, h, world, app_conn, owner):
    r = await client.post("/api/v1/tickets", json={"project_id": str(world.project), "title": "audited"},
                          headers=h("alice"))
    assert r.status_code == 201
    logs = (await client.get("/api/v1/audit-logs?action=ticket.create&limit=5", headers=h("auditor"))).json()
    assert logs and all(e["action"] == "ticket.create" for e in logs)
    assert (await client.get("/api/v1/audit-logs", headers=h("alice"))).status_code == 403
    v = (await client.get("/api/v1/audit-logs/verify", headers=h("auditor"))).json()
    assert v["intact"] is True and v["entries_checked"] > 5

    # The runtime role cannot modify audit rows (privilege + trigger)
    with pytest.raises(asyncpg.InsufficientPrivilegeError):
        await app_conn.execute("UPDATE audit_logs SET action = 'x'")
    with pytest.raises(asyncpg.InsufficientPrivilegeError):
        await app_conn.execute("DELETE FROM audit_logs")
    # Even the owner is stopped by the trigger
    with pytest.raises(asyncpg.InsufficientPrivilegeError):
        await owner.execute("UPDATE audit_logs SET action = 'x' WHERE seq = 1")
    # Tampering below the trigger (owner disables it) is detected by the hash chain
    await owner.execute("ALTER TABLE audit_logs DISABLE TRIGGER audit_append_only")
    await owner.execute("UPDATE audit_logs SET action = 'tampered' WHERE seq = 2")
    await owner.execute("ALTER TABLE audit_logs ENABLE TRIGGER audit_append_only")
    v = (await client.get("/api/v1/audit-logs/verify", headers=h("auditor"))).json()
    assert v["intact"] is False and v["first_broken_seq"] == 2


async def test_health_endpoints(client):
    assert (await client.get("/healthz/liveness")).json() == {"status": "ok"}
    r = await client.get("/healthz/readiness")
    assert r.status_code == 200 and r.json()["checks"]["database"]["ok"] is True
    assert "x-correlation-id" in r.headers


async def test_browser_refresh_cookie_is_httponly_and_rotates(client, world):
    r = await client.post("/api/v1/auth/login", json={"email": "bob@test.local", "password": PASSWORD,
                                                      "use_cookie": True})
    assert r.status_code == 200 and r.json()["refresh_token"] is None
    setc = r.headers["set-cookie"].lower()
    assert "cslms_rt=" in setc and "httponly" in setc and "samesite=strict" in setc and "path=/api/v1/auth" in setc
    first = client.cookies.get("cslms_rt")
    r2 = await client.post("/api/v1/auth/refresh")
    assert r2.status_code == 200 and r2.json()["access_token"]
    assert client.cookies.get("cslms_rt") != first          # rotated
    await client.post("/api/v1/auth/logout")
    assert (await client.post("/api/v1/auth/refresh")).status_code == 401
    client.cookies.clear()
