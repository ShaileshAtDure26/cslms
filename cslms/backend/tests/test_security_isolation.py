"""Spec §9.1 negative security & isolation suite (SEC-T01..T10) + RLS wall tests."""

from __future__ import annotations

import uuid

import asyncpg
import pytest

pytestmark = pytest.mark.asyncio(loop_scope="session")


async def _create(client, h, who, world, **extra):
    body = {"project_id": str(world.project), "title": extra.pop("title", "Login page fails"),
            "description": "Steps...", "type": "defect", **extra}
    r = await client.post("/api/v1/tickets", json=body, headers=h(who))
    assert r.status_code == 201, r.text
    return r.json()


async def test_sec_t01_unauthenticated(client, world):
    r = await client.get("/api/v1/tickets/ACME-1")
    assert r.status_code == 401
    assert r.headers["content-type"].startswith("application/problem+json")
    assert "title" in r.json() and "Login" not in r.text
    r = await client.get("/api/v1/tickets", headers={"Authorization": "Bearer not-a-jwt"})
    assert r.status_code == 401


async def test_sec_t02_cross_tenant_get_is_404(client, h, world):
    b = await _create(client, h, "bob", world, title="Globex secret outage")
    for ref in (b["id"], b["key"]):
        r = await client.get(f"/api/v1/tickets/{ref}", headers=h("alice"))
        assert r.status_code == 404
        assert "Globex" not in r.text
    # Identical response for a ticket that does not exist at all (anti-enumeration)
    missing = await client.get(f"/api/v1/tickets/{uuid.uuid4()}", headers=h("alice"))
    foreign = await client.get(f"/api/v1/tickets/{b['id']}", headers=h("alice"))
    assert missing.status_code == foreign.status_code == 404
    strip = lambda j: {k: v for k, v in j.items() if k != "correlation_id"}  # noqa: E731
    assert strip(missing.json()) == strip(foreign.json())
    # Comments / transitions / updates on foreign tickets are equally invisible
    assert (await client.get(f"/api/v1/tickets/{b['id']}/comments", headers=h("alice"))).status_code == 404
    assert (await client.post(f"/api/v1/tickets/{b['id']}/comments", json={"content": "x"},
                              headers=h("alice"))).status_code == 404
    assert (await client.patch(f"/api/v1/tickets/{b['id']}", json={"version": 1, "title": "pwn"},
                               headers=h("alice"))).status_code == 404


async def test_sec_t03_search_and_facets_are_tenant_scoped(client, h, world):
    await _create(client, h, "bob", world, title="Quantum flux capacitor overheating")
    await _create(client, h, "andy_mgr", world, title="Acme invoice export broken")
    r = await client.post("/api/v1/tickets/search", json={"q": "quantum flux capacitor"}, headers=h("andy_mgr"))
    assert r.status_code == 200
    assert r.json()["items"] == []
    assert sum(r.json()["facets"]["stage"].values()) == 0
    r = await client.post("/api/v1/tickets/search", json={"limit": 100}, headers=h("andy_mgr"))
    keys = [i["key"] for i in r.json()["items"]]
    assert keys and all(k.startswith("ACME-") for k in keys)
    assert sum(r.json()["facets"]["stage"].values()) == len(keys)


async def test_key_counters_do_not_leak_volume(client, h, world):
    a1 = await _create(client, h, "alice", world)
    a2 = await _create(client, h, "alice", world)
    for _ in range(3):
        await _create(client, h, "bob", world)
    n1, n2 = int(a1["key"].split("-")[1]), int(a2["key"].split("-")[1])
    assert a1["key"].startswith("ACME-") and n2 == n1 + 1   # Globex activity is invisible


async def test_end_user_sees_only_own_manager_sees_org(client, h, world):
    t = await _create(client, h, "amy", world, title="Amy private request")
    assert (await client.get(f"/api/v1/tickets/{t['id']}", headers=h("alice"))).status_code == 404
    assert (await client.get(f"/api/v1/tickets/{t['id']}", headers=h("andy_mgr"))).status_code == 200


async def test_scoped_staff_cannot_see_other_tenants(client, h, world):
    a = await _create(client, h, "alice", world)
    b = await _create(client, h, "bob", world)
    assert (await client.get(f"/api/v1/tickets/{a['id']}", headers=h("scoped_agent"))).status_code == 404
    assert (await client.get(f"/api/v1/tickets/{b['id']}", headers=h("scoped_agent"))).status_code == 200


async def test_sec_t06_internal_notes_never_reach_customer(client, h, world):
    t = await _create(client, h, "alice", world)
    r = await client.post(f"/api/v1/tickets/{t['id']}/comments",
                          json={"content": "INTERNAL: root cause is SQL bug in billing", "audience": "internal"},
                          headers=h("agent"))
    assert r.status_code == 201 and r.json()["audience"] == "internal"
    await client.post(f"/api/v1/tickets/{t['id']}/comments",
                      json={"content": "We are looking into it", "audience": "public"}, headers=h("agent"))
    cust = await client.get(f"/api/v1/tickets/{t['id']}/comments", headers=h("alice"))
    assert cust.status_code == 200
    assert "INTERNAL" not in cust.text and "root cause" not in cust.text
    assert [c["content"] for c in cust.json()] == ["We are looking into it"]
    assert all("is_internal" not in c and "author_id" not in c for c in cust.json())
    assert cust.json()[0]["author_name"] == "Support Team"
    staff = await client.get(f"/api/v1/tickets/{t['id']}/comments", headers=h("agent"))
    assert {c["audience"] for c in staff.json()} == {"internal", "public"}
    # Staff must declare the audience explicitly (COM-02)
    r = await client.post(f"/api/v1/tickets/{t['id']}/comments", json={"content": "no audience"}, headers=h("agent"))
    assert r.status_code == 422


async def test_customer_projection_omits_technical_fields(client, h, world):
    t = await _create(client, h, "alice", world)
    for forbidden in ("story_points", "arch_risk_score", "assignee_id", "status_reason", "severity",
                      "organization_id", "reporter_id", "status"):
        assert forbidden not in t
    assert t["stage"] == "Submitted"


async def test_sec_t08_mass_assignment_rejected(client, h, world):
    body = {"project_id": str(world.project), "title": "x", "is_internal": True, "status": "closed"}
    r = await client.post("/api/v1/tickets", json=body, headers=h("alice"))
    assert r.status_code == 422
    body = {"project_id": str(world.project), "title": "x", "organization_id": str(world.org_b)}
    r = await client.post("/api/v1/tickets", json=body, headers=h("alice"))
    assert r.status_code == 422
    t = await _create(client, h, "alice", world)
    r = await client.patch(f"/api/v1/tickets/{t['id']}", json={"version": t["version"], "priority": "p1"},
                           headers=h("alice"))
    assert r.status_code == 422


async def test_sec_t10_workflow_jump_blocked(client, h, world):
    t = await _create(client, h, "alice", world)
    r = await client.post(f"/api/v1/tickets/{t['id']}/transitions", json={"to_status": "verified"}, headers=h("dev"))
    assert r.status_code == 400
    assert r.json()["type"] == "urn:cslms:problem:invalid-transition"
    # Valid edge, wrong role
    r = await client.post(f"/api/v1/tickets/{t['id']}/transitions",
                          json={"to_status": "triaged", "severity": "high", "priority": "p2"}, headers=h("dev"))
    assert r.status_code == 403
    # Customer cannot transition at all
    r = await client.post(f"/api/v1/tickets/{t['id']}/transitions",
                          json={"to_status": "triaged", "severity": "high", "priority": "p2"}, headers=h("alice"))
    assert r.status_code == 403
    # Status cannot be PATCHed directly
    r = await client.patch(f"/api/v1/tickets/{t['id']}", json={"version": 1, "status": "closed"}, headers=h("agent"))
    assert r.status_code == 422


async def test_system_admin_has_no_business_data_read(client, h, world):
    t = await _create(client, h, "alice", world)
    assert (await client.get(f"/api/v1/tickets/{t['id']}", headers=h("admin"))).status_code == 404


async def test_optimistic_lock_conflict(client, h, world):
    t = await _create(client, h, "alice", world)
    ok = await client.patch(f"/api/v1/tickets/{t['id']}", json={"version": t["version"], "title": "v2"},
                            headers=h("agent"))
    assert ok.status_code == 200
    stale = await client.patch(f"/api/v1/tickets/{t['id']}", json={"version": t["version"], "title": "v3"},
                               headers=h("agent"))
    assert stale.status_code == 409


async def test_xss_neutralised_on_ingest(client, h, world):
    t = await _create(client, h, "alice", world, title="<script>alert(1)</script>Broken <b>page</b>",
                      description="<img src=x onerror=alert(1)> a < b &lt;script&gt;")
    assert "<script" not in t["title"] and "<b>" not in t["title"]
    assert "onerror" not in t["description"] and "<script" not in t["description"]
    assert "a < b" in t["description"]


# ------------------------------------------------------------- RLS (Wall 3) --

async def _ctx(conn, kind, tenant="", scope="", user=""):
    await conn.execute("SELECT set_config('app.principal_kind',$1,false), set_config('app.tenant_id',$2,false),"
                       " set_config('app.staff_scope',$3,false), set_config('app.user_id',$4,false)",
                       kind, tenant, scope, user)


async def test_rls_no_context_returns_nothing(app_conn, client, h, world):
    await _create(client, h, "alice", world)
    assert await app_conn.fetchval("SELECT count(*) FROM tickets") == 0
    assert await app_conn.fetchval("SELECT count(*) FROM organizations") == 0
    assert await app_conn.fetchval("SELECT count(*) FROM users") == 0


async def test_rls_customer_context_isolated_even_without_where(app_conn, client, h, world):
    await _create(client, h, "bob", world)
    await _ctx(app_conn, "customer", tenant=str(world.org_a))
    orgs = {r["organization_id"] for r in await app_conn.fetch("SELECT organization_id FROM tickets")}
    assert orgs == {world.org_a}
    assert await app_conn.fetchval("SELECT count(*) FROM ticket_comments WHERE is_internal") == 0
    assert await app_conn.fetchval("SELECT count(*) FROM requirement_specs") == 0
    # Cannot write into another tenant
    with pytest.raises(asyncpg.InsufficientPrivilegeError):
        await app_conn.execute(
            "INSERT INTO tickets (key, organization_id, project_id, reporter_id, title) VALUES ($1,$2,$3,$4,'x')",
            "GLBX-999", world.org_b, world.project, world.users["alice"])


async def test_rls_tenant_id_immutable(owner, client, h, world):
    t = await _create(client, h, "alice", world)
    with pytest.raises(asyncpg.CheckViolationError):
        await owner.execute("UPDATE tickets SET organization_id = $1 WHERE id = $2", world.org_b, uuid.UUID(t["id"]))


async def test_app_role_is_not_owner_and_cannot_bypass(app_conn):
    row = await app_conn.fetchrow("SELECT rolsuper, rolbypassrls FROM pg_roles WHERE rolname = current_user")
    assert row["rolsuper"] is False and row["rolbypassrls"] is False
    with pytest.raises(asyncpg.InsufficientPrivilegeError):
        await app_conn.execute("ALTER TABLE tickets DISABLE ROW LEVEL SECURITY")


async def test_customers_filter_by_stage_not_internal_status(client, h, world):
    r = await client.post("/api/v1/tickets/search", json={"status": ["pending_ccb"]}, headers=h("andy_mgr"))
    assert r.status_code == 422
    r = await client.post("/api/v1/tickets/search", json={"stage": ["Submitted"]}, headers=h("andy_mgr"))
    assert r.status_code == 200 and all(i["stage"] == "Submitted" for i in r.json()["items"])
