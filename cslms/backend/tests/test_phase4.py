"""Phase 4: QA repository/runs/ingest, CI tokens, releases & deployment, dashboards, exports, rate limits."""

from __future__ import annotations

import csv
import io
import uuid

import asyncpg
import pytest
from openpyxl import load_workbook

pytestmark = pytest.mark.asyncio(loop_scope="session")


async def _new(client, h, world, who="alice", title="Report shows wrong totals", type_="defect"):
    r = await client.post("/api/v1/tickets", headers=h(who),
                          json={"project_id": str(world.project), "title": title, "type": type_})
    assert r.status_code == 201, r.text
    return r.json()


async def _go(client, h, who, ref, to, expect=200, **f):
    r = await client.post(f"/api/v1/tickets/{ref}/transitions", headers=h(who), json={"to_status": to, **f})
    assert r.status_code == expect, f"{to}: {r.status_code} {r.text}"
    return r.json()


async def _case(client, h, world, title="Totals add up", ref=None):
    r = await client.post(f"/api/v1/projects/{world.project}/test-cases", headers=h("qa"), json={
        "title": title, "steps": [{"action": "Open report", "expected": "Totals equal line sum"}],
        "expected_result": "Totals correct", **({"automation_ref": ref} if ref else {})})
    assert r.status_code == 201, r.text
    return r.json()


async def _to_in_verification(client, h, world, owner, title, who="alice"):
    t = await _new(client, h, world, who=who, title=title)
    await _go(client, h, "agent", t["id"], "triaged", severity="medium", priority="p3")
    await _go(client, h, "agent", t["id"], "assigned", assignee_id=str(world.users["dev"]))
    await _go(client, h, "dev", t["id"], "in_progress")
    await owner.execute("INSERT INTO scm_links (ticket_id, kind, external_id, state) VALUES ($1,'pull_request','9','merged')",
                        uuid.UUID(t["id"]))
    await _go(client, h, "dev", t["id"], "resolved", fix_version="3.0.0", resolution_code="fixed",
              customer_resolution_summary=f"Fixed: {title}")
    await _go(client, h, "dev", t["id"], "in_verification", target_environment_id=str(world.qa_env))
    return t


async def _verified(client, h, world, owner, title, who="alice"):
    t = await _to_in_verification(client, h, world, owner, title, who=who)
    case = await _case(client, h, world, title=f"Check {title}")
    await client.post(f"/api/v1/test-cases/{case['id']}/links", headers=h("qa"), json={"ticket": t["key"]})
    run = (await client.post(f"/api/v1/projects/{world.project}/test-runs", headers=h("qa"),
                             json={"name": f"verify {t['key']}"})).json()
    r = await client.post(f"/api/v1/test-runs/{run['id']}/results", headers=h("qa"),
                          json={"test_case_id": case["id"], "outcome": "passed", "ticket": t["key"]})
    assert r.status_code == 201
    await _go(client, h, "qa", t["id"], "verified")
    return t


# ---------------------------------------------------------------------- QA --

async def test_qa_repository_runs_and_auto_defect(client, h, world, owner):
    t = await _to_in_verification(client, h, world, owner, "Invoice rounding")
    await owner.execute("INSERT INTO builds (project_id, version, git_sha) VALUES ($1, 'b-101', $2)", world.project, "c" * 40)
    build = await owner.fetchval("SELECT id FROM builds WHERE version = 'b-101'")
    assert (await client.post(f"/api/v1/projects/{world.project}/test-cases", headers=h("dev"),
                              json={"title": "x"})).status_code == 403
    case = await _case(client, h, world, title="Rounding to 2 decimals")
    assert case["key"].startswith("TC-") and case["version"] == 1
    assert (await client.post(f"/api/v1/test-cases/{case['id']}/links", headers=h("qa"),
                              json={"ticket": t["key"]})).status_code == 201
    run = (await client.post(f"/api/v1/projects/{world.project}/test-runs", headers=h("qa"), json={
        "name": "Sprint 14 verification", "environment_id": str(world.qa_env), "build_id": str(build)})).json()
    r = await client.post(f"/api/v1/test-runs/{run['id']}/results", headers=h("qa"), json={
        "test_case_id": case["id"], "outcome": "failed", "ticket": t["key"], "evidence": "Total off by 0.01"})
    assert r.status_code == 201 and r.json()["defect_key"]
    defect = (await client.get(f"/api/v1/tickets/{r.json()['defect_key']}", headers=h("qa"))).json()
    assert defect["type"] == "defect" and defect["organization_id"] == str(world.internal_org)    # internal record
    assert "qa-1" in defect["environment_details"] and "b-101" in defect["environment_details"]   # QA-05 context
    assert "Total off by 0.01" in defect["description"]
    graph = (await client.get(f"/api/v1/tickets/{defect['key']}/graph", headers=h("architect"))).json()
    assert t["key"] in {n["key"] for n in graph["nodes"]}
    # The customer never sees the internal defect
    assert (await client.get(f"/api/v1/tickets/{defect['key']}", headers=h("alice"))).status_code == 404
    # Failing latest result blocks verification (QA-06); re-test passes it
    await _go(client, h, "qa", t["id"], "verified", expect=422)
    await client.post(f"/api/v1/test-runs/{run['id']}/results", headers=h("qa"), json={
        "test_case_id": case["id"], "outcome": "passed", "ticket": t["key"], "create_defect": False})
    tests = (await client.get(f"/api/v1/tickets/{t['key']}/tests", headers=h("qa"))).json()
    assert tests[0]["last_outcome"] == "passed"
    await _go(client, h, "qa", t["id"], "verified")
    # Content edits bump the case version; stale edits conflict
    r = await client.patch(f"/api/v1/test-cases/{case['id']}", headers=h("qa"), json={"version": 1, "title": "Rounding v2"})
    assert r.json()["version"] == 2
    assert (await client.patch(f"/api/v1/test-cases/{case['id']}", headers=h("qa"),
                               json={"version": 1, "title": "x"})).status_code == 409


JUNIT = b"""<?xml version="1.0"?>
<testsuites><testsuite name="billing">
  <testcase classname="billing.InvoiceTest" name="test_totals" time="0.42"/>
  <testcase classname="billing.InvoiceTest" name="test_tax" time="0.10"><failure message="expected 19 got 18">trace</failure></testcase>
  <testcase classname="billing.InvoiceTest" name="test_legacy"><skipped/></testcase>
</testsuite></testsuites>"""

XXE = b"""<?xml version="1.0"?><!DOCTYPE x [<!ENTITY e SYSTEM "file:///etc/passwd">]>
<testsuites><testsuite><testcase name="&e;"/></testsuite></testsuites>"""

CUCUMBER = b"""[{"uri": "login.feature", "elements": [
  {"id": "login;valid-user", "name": "Valid user", "type": "scenario",
   "steps": [{"result": {"status": "passed", "duration": 2000000}}]},
  {"id": "login;locked-user", "name": "Locked user", "type": "scenario",
   "steps": [{"result": {"status": "failed", "error_message": "no lockout banner"}}]}]}]"""


async def test_ci_token_ingest_and_automated_verification(client, h, world, owner):
    # Service account (QA role, project-scoped) + token
    assert (await client.post("/api/v1/service-accounts", headers=h("qa"), json={
        "name": "CI bot", "role": "qa_engineer", "project_id": str(world.project)})).status_code == 403
    bad = await client.post("/api/v1/service-accounts", headers=h("admin"), json={
        "name": "CI bot", "role": "system_admin", "scope_type": "global"})
    assert bad.status_code == 422
    sa = (await client.post("/api/v1/service-accounts", headers=h("admin"), json={
        "name": "GitLab CI", "role": "qa_engineer", "project_id": str(world.project)})).json()
    tok = (await client.post(f"/api/v1/service-accounts/{sa['id']}/tokens", headers=h("admin"),
                             json={"name": "pipeline", "expires_days": 30})).json()
    pat = {"Authorization": f"Bearer {tok['token']}"}
    assert tok["token"].startswith("cslms_pat_")
    assert tok["token"] not in (await client.get("/api/v1/service-accounts", headers=h("admin"))).text
    assert await owner.fetchval("SELECT count(*) FROM api_tokens WHERE token_hash = $1", tok["token"]) == 0

    t = await _to_in_verification(client, h, world, owner, "Tax rate wrong")
    case = await _case(client, h, world, title="Tax", ref="billing.InvoiceTest.test_totals")
    await client.post(f"/api/v1/test-cases/{case['id']}/links", headers=h("qa"), json={"ticket": t["key"]})

    run = await client.post(f"/api/v1/projects/{world.project}/test-runs", headers=pat, json={"name": "CI #812"})
    assert run.status_code == 201, run.text
    rid = run.json()["id"]
    r = await client.post(f"/api/v1/test-runs/{rid}/import?format=junit", headers=pat,
                          files={"file": ("report.xml", JUNIT, "application/xml")})
    assert r.status_code == 200, r.text
    s = r.json()
    assert (s["total"], s["matched"], s["created"], s["passed"], s["failed"], s["skipped"]) == (3, 1, 2, 1, 1, 1)
    # XXE / entity payloads are rejected, never resolved
    r = await client.post(f"/api/v1/test-runs/{rid}/import?format=junit", headers=pat,
                          files={"file": ("x.xml", XXE, "application/xml")})
    assert r.status_code == 422
    r = await client.post(f"/api/v1/test-runs/{rid}/import?format=cucumber", headers=pat,
                          files={"file": ("c.json", CUCUMBER, "application/json")})
    assert r.json()["passed"] == 1 and r.json()["failed"] == 1
    # Automated pass on the linked case satisfies the QA-06 gate (executed by the service account, not the dev)
    await _go(client, h, "qa", t["id"], "verified")
    # The token is confined to its role and project
    assert (await client.get("/api/v1/service-accounts", headers=pat)).status_code == 403
    assert (await client.get("/api/v1/tickets", headers={"Authorization": "Bearer cslms_pat_xxxxxxxx_bad"})).status_code == 401
    # Revocation is immediate
    tid = (await client.get("/api/v1/service-accounts", headers=h("admin"))).json()
    token_id = next(x for a in tid for x in (a["tokens"] or []) if x["name"] == "pipeline")["id"]
    assert (await client.delete(f"/api/v1/api-tokens/{token_id}", headers=h("admin"))).status_code == 204
    assert (await client.get(f"/api/v1/test-runs/{rid}", headers=pat)).status_code == 401


# ---------------------------------------------------------------- releases --

async def test_release_readiness_deploy_and_tenant_notes(client, h, world, owner):
    from app.worker import run_once
    a = await _verified(client, h, world, owner, "Export to Excel times out")
    b = await _verified(client, h, world, owner, "Dashboard blank after login")
    bob_t = await _verified(client, h, world, owner, "Globex-only private fix", who="bob")

    rel = (await client.post(f"/api/v1/projects/{world.project}/releases", headers=h("relmgr"),
                             json={"version": f"3.0.{uuid.uuid4().hex[:4]}", "name": "Spring"})).json()
    rid = rel["id"]
    assert (await client.post(f"/api/v1/projects/{world.project}/releases", headers=h("dev"),
                              json={"version": "x"})).status_code == 403
    r = await client.post(f"/api/v1/releases/{rid}/items", headers=h("relmgr"),
                          json={"tickets": [a["key"], b["key"], bob_t["key"]]})
    assert r.status_code == 201 and len(r.json()["added"]) == 3

    # Risky item without CCB approval + an open critical defect linked to scope -> blockers
    await owner.execute("UPDATE tickets SET arch_risk_score = 70 WHERE id = $1", uuid.UUID(b["id"]))
    crit = (await client.post("/api/v1/tickets", headers=h("agent"), json={
        "project_id": str(world.project), "title": "Crash on export", "type": "defect", "severity": "critical",
        "priority": "p1"})).json()
    await client.post(f"/api/v1/tickets/{crit['id']}/links", headers=h("architect"),
                      json={"target": a["key"], "link_type": "blocks"})
    ready = (await client.get(f"/api/v1/releases/{rid}/readiness", headers=h("relmgr"))).json()
    failed = {c["key"] for c in ready["checks"] if not c["passed"]}
    assert ready["ready"] is False and failed == {"ccb", "defects"}
    await client.post(f"/api/v1/releases/{rid}/status", headers=h("relmgr"), json={"to": "readiness_review"})
    r = await client.post(f"/api/v1/releases/{rid}/status", headers=h("relmgr"), json={"to": "approved"})
    assert r.status_code == 409 and crit["key"] in r.json()["detail"]
    # Resolve the blockers
    await owner.execute("INSERT INTO ccb_reviews (ticket_id, status, opened_by) VALUES ($1, 'approved', $2)",
                        uuid.UUID(b["id"]), world.users["ccb"])
    await owner.execute("UPDATE tickets SET status = 'closed' WHERE id = $1", uuid.UUID(crit["id"]))
    r = await client.post(f"/api/v1/releases/{rid}/status", headers=h("relmgr"), json={"to": "approved"})
    assert r.status_code == 200 and r.json()["status"] == "approved" and r.json()["readiness_report"]["ready"]
    # Scope is frozen after approval
    assert (await client.post(f"/api/v1/releases/{rid}/items", headers=h("relmgr"),
                              json={"tickets": [crit["key"]]})).status_code == 409

    # QA-08 regression run compiled from scope
    reg = await client.post(f"/api/v1/releases/{rid}/regression-run", headers=h("qa"))
    assert reg.status_code == 201 and reg.json()["cases"] >= 2

    # Deployments: staging records only; production releases scope through the workflow
    await owner.execute("INSERT INTO environments (project_id, name, kind) VALUES ($1, 'staging', 'staging'), "
                        "($1, 'prod', 'production') ON CONFLICT DO NOTHING", world.project)
    envs = {r["name"]: r["id"] for r in await owner.fetch("SELECT id, name FROM environments WHERE project_id = $1",
                                                          world.project)}
    build = await owner.fetchval("INSERT INTO builds (project_id, version, git_sha, image_digest) VALUES ($1, $2, $3, $4) "
                                 "RETURNING id", world.project, f"rel-{rid[:6]}", "d" * 40, "sha256:" + "e" * 64)
    st = await client.post(f"/api/v1/releases/{rid}/deployments", headers=h("relmgr"),
                           json={"environment_id": str(envs["staging"]), "build_id": str(build)})
    assert st.status_code == 201 and st.json()["released_items"] == []
    pr = await client.post(f"/api/v1/releases/{rid}/deployments", headers=h("relmgr"),
                           json={"environment_id": str(envs["prod"]), "build_id": str(build), "external_ref": "deploy-77"})
    assert pr.status_code == 201 and set(pr.json()["released_items"]) == {a["key"], b["key"], bob_t["key"]}
    detail = (await client.get(f"/api/v1/releases/{rid}", headers=h("relmgr"))).json()
    assert detail["status"] == "released" and len(detail["deployments"]) == 2
    assert (await client.get(f"/api/v1/tickets/{a['key']}", headers=h("alice"))).json()["stage"] == "Released"
    # REL-05: archive is immutable and integrity-checked
    arch = (await client.get(f"/api/v1/releases/{rid}/archive", headers=h("relmgr"))).json()
    assert all(d["integrity_ok"] for d in arch) and arch[-1]["manifest"]["build"]["git_sha"] == "d" * 40
    with pytest.raises(asyncpg.InsufficientPrivilegeError):
        await owner.execute("UPDATE deployments SET git_sha = $1 WHERE release_id = $2", "f" * 40, uuid.UUID(rid))

    # REL-03: tenant-filtered customer notes
    alice_notes = (await client.get("/api/v1/portal/release-notes", headers=h("alice"))).json()
    mine = next(n for n in alice_notes if n["version"] == rel["version"])
    keys = {e["key"] for e in mine["fixes"] + mine["enhancements"]}
    assert a["key"] in keys and bob_t["key"] not in keys and "Globex" not in str(mine)
    bob_notes = next(n for n in (await client.get("/api/v1/portal/release-notes", headers=h("bob"))).json()
                     if n["version"] == rel["version"])
    assert {e["key"] for e in bob_notes["fixes"]} == {bob_t["key"]}
    internal = (await client.get(f"/api/v1/releases/{rid}/notes", headers=h("relmgr"))).json()
    assert a["key"] in internal["notes"] and bob_t["key"] in internal["notes"]
    assert (await client.get(f"/api/v1/releases/{rid}", headers=h("alice"))).status_code == 404
    for _ in range(50):                                   # drain the whole backlog
        if (await run_once(with_sla=False))["outbox"] == 0:
            break
    n = await owner.fetchval("""SELECT count(*) FROM notifications n JOIN outbox_events e ON e.id = n.event_id
                                 WHERE e.aggregate_id = $1 AND e.event_type = 'ticket.transitioned'
                                   AND n.user_id = $2""", uuid.UUID(a["id"]), world.users["alice"])
    assert n >= 1


# ---------------------------------------------------------------- reporting --

async def test_dashboard_scoping(client, h, world):
    staff = (await client.get("/api/v1/reports/dashboard?days=30", headers=h("manager_support"))).json()
    assert {"mttr_hours", "sla", "reopened", "weekly", "workload", "open_by_priority"} <= staff.keys()
    cust = (await client.get("/api/v1/reports/dashboard?days=30", headers=h("andy_mgr"))).json()
    assert "workload" not in cust and "open_by_status" not in cust and "open_by_stage" in cust
    assert cust["items_in_scope"] < staff["items_in_scope"]
    assert (await client.get("/api/v1/reports/dashboard", headers=h("alice"))).status_code == 403


async def test_sec_t05_export_formula_injection_end_to_end(client, h, world):
    payload = "=CMD|' /C calc'!A0"
    await _new(client, h, world, who="andy_mgr", title=payload)
    await _new(client, h, world, who="bob", title="+SUM(Globex secret)")
    r = await client.get("/api/v1/tickets/export?format=csv&q=CMD", headers=h("andy_mgr"))
    assert r.status_code == 200 and r.headers["content-disposition"].startswith("attachment")
    rows = list(csv.reader(io.StringIO(r.text.lstrip("﻿"))))
    assert rows[0][:4] == ["key", "title", "type", "stage"]
    titles = [row[1] for row in rows[1:]]
    assert "'" + payload in titles and payload not in titles
    full = (await client.get("/api/v1/tickets/export?format=csv", headers=h("andy_mgr"))).text
    assert "Globex" not in full and "GLBX-" not in full                          # row-level access
    x = await client.get("/api/v1/tickets/export?format=xlsx&q=CMD", headers=h("manager_support"))
    ws = load_workbook(io.BytesIO(x.content)).active
    cells = [c for row in ws.iter_rows(min_row=2) for c in row if c.value and "CMD" in str(c.value)]
    assert cells and all(c.data_type == "s" and str(c.value).startswith("'=") for c in cells)
    assert (await client.get("/api/v1/tickets/export", headers=h("alice"))).status_code == 403
    assert (await client.get("/api/v1/tickets/export", headers=h("dev"))).status_code == 403


async def test_saved_searches_shared_within_tenant_only(client, h, world):
    r = await client.post("/api/v1/saved-searches", headers=h("andy_mgr"), json={
        "name": "Open defects", "query": {"type": ["defect"], "stage": ["Submitted"]}, "is_shared": True})
    assert r.status_code == 201
    sid = r.json()["id"]
    assert "Open defects" in str((await client.get("/api/v1/saved-searches", headers=h("amy"))).json())
    assert "Open defects" not in str((await client.get("/api/v1/saved-searches", headers=h("bob"))).json())
    assert (await client.delete(f"/api/v1/saved-searches/{sid}", headers=h("amy"))).status_code == 404
    assert (await client.delete(f"/api/v1/saved-searches/{sid}", headers=h("andy_mgr"))).status_code == 204


async def test_login_rate_limit(client):
    from app.core import ratelimit
    from app.core.config import get_settings
    s = get_settings()
    old = s.login_rate_per_minute
    ratelimit._local.clear()
    s.login_rate_per_minute = 3
    try:
        codes = [(await client.post("/api/v1/auth/login", json={"email": "nobody@test.local", "password": "x"}))
                 for _ in range(5)]
        assert [c.status_code for c in codes] == [401, 401, 401, 429, 429]
        assert int(codes[-1].headers["retry-after"]) > 0
    finally:
        s.login_rate_per_minute = old
        ratelimit._local.clear()


async def test_audit_sealer_cannot_be_abused(client, h, world, app_conn, owner):
    await app_conn.execute("SELECT set_config('app.principal_kind','system',false)")
    # Callers cannot forge hash-chain fields on insert
    await app_conn.execute("""INSERT INTO audit_logs (actor_kind, action, entity_type, prev_hash, row_hash, chain_pos)
                              VALUES ('system', 'forge.attempt', 'test', 'x', 'y', 999999)""")
    row = await owner.fetchrow("SELECT prev_hash, row_hash, chain_pos FROM audit_logs WHERE action = 'forge.attempt'")
    assert row["row_hash"] is None and row["chain_pos"] is None
    # The app role cannot UPDATE, even when it fakes the sealing flag
    await app_conn.execute("SELECT set_config('cslms.sealing','on',false)")
    with pytest.raises(asyncpg.InsufficientPrivilegeError):
        await app_conn.execute("UPDATE audit_logs SET row_hash = repeat('a',64), chain_pos = 999999 "
                               "WHERE action = 'forge.attempt'")
    # The owner outside the sealer cannot either
    with pytest.raises(asyncpg.InsufficientPrivilegeError):
        await owner.execute("UPDATE audit_logs SET action = 'x' WHERE action = 'forge.attempt'")
    # Sealing assigns contiguous chain positions and the chain verifies
    sealed = await app_conn.fetchval("SELECT cslms_sec.seal_audit(100000)")
    assert sealed >= 1
    gaps = await owner.fetchval("""SELECT count(*) FROM (SELECT chain_pos - LAG(chain_pos) OVER (ORDER BY chain_pos) d
                                     FROM audit_logs WHERE chain_pos IS NOT NULL) s WHERE d <> 1""")
    assert gaps == 0
    assert await owner.fetchval("SELECT count(*) FROM audit_logs WHERE chain_pos IS NULL") == 0


async def test_comments_are_paginated(client, h, world):
    t = await _new(client, h, world, title="Chatty ticket")
    for i in range(105):
        await client.post(f"/api/v1/tickets/{t['id']}/comments", headers=h("alice"), json={"content": f"msg {i}"})
    page = (await client.get(f"/api/v1/tickets/{t['id']}/comments", headers=h("alice"))).json()
    assert len(page) == 100 and page[-1]["content"] == "msg 104" and page[0]["content"] == "msg 5"
    older = (await client.get(f"/api/v1/tickets/{t['id']}/comments",
                              params={"before": page[0]["created_at"]}, headers=h("alice"))).json()
    assert [c["content"] for c in older] == [f"msg {i}" for i in range(5)]
    assert (await client.get(f"/api/v1/tickets/{t['id']}/comments?limit=500", headers=h("alice"))).status_code == 422
