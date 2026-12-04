"""Spec §4 state machine with all cross-module guards; E2E-01 and E2E-06."""

from __future__ import annotations

import uuid

import pytest

pytestmark = pytest.mark.asyncio(loop_scope="session")


async def _new(client, h, world, who="alice", title="Need SSO support"):
    r = await client.post("/api/v1/tickets", json={"project_id": str(world.project), "title": title,
                                                   "type": "enhancement"}, headers=h(who))
    assert r.status_code == 201, r.text
    return r.json()


async def _go(client, h, who, tid, to, expect=200, **fields):
    r = await client.post(f"/api/v1/tickets/{tid}/transitions", json={"to_status": to, **fields}, headers=h(who))
    assert r.status_code == expect, f"{to}: {r.status_code} {r.text}"
    return r.json()


async def test_e2e_01_happy_path_intake_to_closure(client, h, world, owner):
    t = await _new(client, h, world)
    tid = uuid.UUID(t["id"])

    # Triage requires severity + priority
    r = await _go(client, h, "agent", tid, "triaged", expect=422)
    assert "Severity and Priority" in r["detail"]
    t2 = await _go(client, h, "agent", tid, "triaged", severity="high", priority="p2")
    assert t2["status"] == "triaged" and "in_analysis" in t2["allowed_transitions"]

    await _go(client, h, "architect", tid, "in_analysis")
    # Analysis incomplete -> cannot go to CCB
    await _go(client, h, "architect", tid, "pending_ccb", expect=422)
    await owner.execute("""INSERT INTO requirement_specs (ticket_id, author_id, technical_spec, api_breaking_change,
                           risk_score, is_complete) VALUES ($1, $2, 'OIDC federation', true, 70, true)""",
                        tid, world.users["architect"])
    await owner.execute("INSERT INTO effort_estimates (ticket_id, discipline, hours, estimated_by) "
                        "VALUES ($1, 'development', 40, $2)", tid, world.users["architect"])
    # High risk / breaking change must not bypass CCB (REQ-05)
    r = await _go(client, h, "architect", tid, "assigned", expect=422, assignee_id=str(world.users["dev"]))
    assert "CCB" in r["detail"]
    await _go(client, h, "architect", tid, "pending_ccb")

    # CCB: not approved yet
    await _go(client, h, "ccb", tid, "assigned", expect=422, assignee_id=str(world.users["dev"]))
    await owner.execute("INSERT INTO ccb_reviews (ticket_id, status, opened_by, decided_at) "
                        "VALUES ($1, 'approved', $2, now())", tid, world.users["director"])
    await _go(client, h, "ccb", tid, "assigned", assignee_id=str(world.users["dev"]))
    await _go(client, h, "dev", tid, "in_progress")

    # Resolve needs fix version, resolution code AND a linked PR (DEV-05)
    r = await _go(client, h, "dev", tid, "resolved", expect=422, fix_version="2.4.0", resolution_code="fixed")
    assert "pull request" in r["detail"]
    await owner.execute("INSERT INTO scm_links (ticket_id, kind, external_id, url, state) "
                        "VALUES ($1, 'pull_request', '42', 'https://git.local/pr/42', 'merged')", tid)
    await _go(client, h, "dev", tid, "resolved", fix_version="2.4.0", resolution_code="fixed",
              customer_resolution_summary="SSO via OIDC is now available.")

    await _go(client, h, "dev", tid, "in_verification", expect=422)          # needs QA env
    await _go(client, h, "dev", tid, "in_verification", target_environment_id=str(world.qa_env))

    # QA gate: no passing run yet
    r = await _go(client, h, "qa", tid, "verified", expect=422)
    assert "QA-06" in r["detail"]
    suite = await owner.fetchval("INSERT INTO test_cases (project_id, key, title, created_by) "
                                 "VALUES ($1, $3, 'SSO login works', $2) RETURNING id",
                                 world.project, world.users["qa"], f"WF-{uuid.uuid4().hex[:8]}")
    run = await owner.fetchval("INSERT INTO test_runs (project_id, environment_id, name, executed_by) "
                               "VALUES ($1, $2, 'verify SSO', $3) RETURNING id",
                               world.project, world.qa_env, world.users["qa"])
    await owner.execute("INSERT INTO test_results (run_id, test_case_id, test_case_version, ticket_id, outcome, "
                        "executed_by) VALUES ($1, $2, 1, $3, 'passed', $4)", run, suite, tid, world.users["qa"])
    await _go(client, h, "qa", tid, "verified")

    # Release requires manifest membership
    await _go(client, h, "relmgr", tid, "released", expect=422)
    rel = await owner.fetchval("INSERT INTO releases (project_id, version) VALUES ($1, '2.4.0') RETURNING id",
                               world.project)
    await owner.execute("INSERT INTO release_items (release_id, ticket_id, added_by) VALUES ($1,$2,$3)",
                        rel, tid, world.users["relmgr"])
    await _go(client, h, "relmgr", tid, "released")

    # Customer sees a safe stage + public resolution summary, then confirms (PORT-05)
    c = (await client.get(f"/api/v1/tickets/{tid}", headers=h("alice"))).json()
    assert c["stage"] == "Released" and c["resolution_summary"].startswith("SSO via OIDC")
    await _go(client, h, "alice", tid, "closed", expect=403)                # end-user cannot
    await _go(client, h, "andy_mgr", tid, "closed")                         # customer manager can
    c = (await client.get(f"/api/v1/tickets/{tid}", headers=h("andy_mgr"))).json()
    assert c["stage"] == "Closed" and c["can_reopen"] is True

    hist = (await client.get(f"/api/v1/tickets/{tid}/transitions", headers=h("agent"))).json()
    assert [x["to_status"] for x in hist] == ["new", "triaged", "in_analysis", "pending_ccb", "assigned",
                                              "in_progress", "resolved", "in_verification", "verified",
                                              "released", "closed"]
    assert (await client.get(f"/api/v1/tickets/{tid}/transitions", headers=h("alice"))).status_code == 403


async def test_e2e_06_qa_rejection_cycle_and_sod(client, h, world, owner):
    t = await _new(client, h, world, title="Typo on invoice")
    tid = uuid.UUID(t["id"])
    await _go(client, h, "agent", tid, "triaged", severity="low", priority="p4")
    await _go(client, h, "agent", tid, "assigned", assignee_id=str(world.users["dev2"]))
    await _go(client, h, "dev2", tid, "in_progress")
    await owner.execute("INSERT INTO scm_links (ticket_id, kind, external_id) VALUES ($1, 'pull_request', '7')", tid)
    await _go(client, h, "dev2", tid, "resolved", fix_version="2.4.1", resolution_code="fixed")
    await _go(client, h, "dev2", tid, "in_verification", target_environment_id=str(world.qa_env))

    # QA logs a failure -> reopen requires a reason
    await _go(client, h, "qa", tid, "reopened", expect=422)
    await _go(client, h, "qa", tid, "reopened", reason="Typo still visible on PDF export")
    t3 = await _go(client, h, "dev2", tid, "in_progress")
    assert t3["status"] == "in_progress" and t3["resolved_at"] is None
    hist = [x["to_status"] for x in (await client.get(f"/api/v1/tickets/{tid}/transitions",
                                                      headers=h("agent"))).json()]
    assert hist[-3:] == ["in_verification", "reopened", "in_progress"]   # history intact (WF-05)


async def test_separation_of_duties_blocks_self_verification(client, h, world, owner):
    """A user holding both developer and QA roles cannot verify their own work (WF-06)."""
    t = await _new(client, h, world, title="SoD check")
    tid = uuid.UUID(t["id"])
    await owner.execute("INSERT INTO user_roles (user_id, role_code, scope_type) VALUES ($1, 'qa_engineer', 'global')",
                        world.users["dev"])
    try:
        await _go(client, h, "agent", tid, "triaged", severity="low", priority="p4")
        await _go(client, h, "agent", tid, "assigned", assignee_id=str(world.users["dev"]))
        await _go(client, h, "dev", tid, "in_progress")
        await owner.execute("INSERT INTO scm_links (ticket_id, kind, external_id) VALUES ($1,'pull_request','8')", tid)
        await _go(client, h, "dev", tid, "resolved", fix_version="1", resolution_code="fixed")
        await _go(client, h, "dev", tid, "in_verification", target_environment_id=str(world.qa_env))
        r = await _go(client, h, "dev", tid, "verified", expect=422)
        assert "Separation of duties" in r["detail"]
    finally:
        await owner.execute("DELETE FROM user_roles WHERE user_id = $1 AND role_code = 'qa_engineer'",
                            world.users["dev"])


async def test_rejection_publishes_customer_rationale(client, h, world):
    t = await _new(client, h, world, title="Please add blockchain")
    await _go(client, h, "agent", t["id"], "rejected", expect=422)
    await _go(client, h, "agent", t["id"], "rejected", reason="Out of product scope for 2027.")
    c = (await client.get(f"/api/v1/tickets/{t['id']}", headers=h("alice"))).json()
    assert c["stage"] == "Declined" and c["resolution_summary"] == "Out of product scope for 2027."
    comments = (await client.get(f"/api/v1/tickets/{t['id']}/comments", headers=h("alice"))).json()
    assert comments[-1]["content"] == "Out of product scope for 2027."
    # Reopen within 14 days requires a justification and a customer manager
    await _go(client, h, "alice", t["id"], "reopened", expect=403, reason="please")
    await _go(client, h, "andy_mgr", t["id"], "reopened", expect=422)
    await _go(client, h, "andy_mgr", t["id"], "reopened", reason="Our regulator now requires it")


async def test_reopen_window_expired(client, h, world, owner):
    t = await _new(client, h, world, title="Old issue")
    await _go(client, h, "agent", t["id"], "rejected", reason="Won't fix")
    await owner.execute("UPDATE tickets SET closed_at = now() - interval '15 days' WHERE id = $1", uuid.UUID(t["id"]))
    r = await _go(client, h, "andy_mgr", t["id"], "reopened", expect=422, reason="still broken")
    assert "14 days" in r["detail"]


async def test_duplicate_requires_same_tenant_canonical(client, h, world):
    a1 = await _new(client, h, world, title="Export slow")
    a2 = await _new(client, h, world, title="Export is slow")
    b1 = await _new(client, h, world, who="bob", title="Export slow (Globex)")
    await _go(client, h, "agent", a2["id"], "duplicate", expect=422)
    await _go(client, h, "agent", a2["id"], "duplicate", expect=422, canonical_ticket_id=b1["id"])
    await _go(client, h, "agent", a2["id"], "duplicate", canonical_ticket_id=a1["id"])
    c = (await client.get(f"/api/v1/tickets/{a2['id']}", headers=h("alice"))).json()
    assert c["stage"] == "Duplicate" and c["duplicate_of_key"] == a1["key"]


async def test_blocked_requires_reason_code(client, h, world, owner):
    t = await _new(client, h, world, title="Blocked case")
    await _go(client, h, "agent", t["id"], "triaged", severity="medium", priority="p3")
    await _go(client, h, "agent", t["id"], "assigned", assignee_id=str(world.users["dev"]))
    await _go(client, h, "dev", t["id"], "in_progress")
    await _go(client, h, "dev", t["id"], "blocked", expect=422, reason="vendor")
    t2 = await _go(client, h, "dev", t["id"], "blocked", reason="Waiting on vendor patch",
                   blocked_reason_code="third_party")
    assert t2["blocked_reason_code"] == "third_party"
    t3 = await _go(client, h, "dev", t["id"], "in_progress", reason="Vendor patch received")
    assert t3["blocked_reason_code"] is None
