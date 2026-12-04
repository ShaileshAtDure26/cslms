"""Phase 3: requirements & risk, CCB governance, dependency graph, agile, SCM webhooks."""

from __future__ import annotations

import datetime as dt
import hashlib
import hmac
import json
import uuid

import asyncpg
import pytest

from app.modules.ccb.service import decide
from app.modules.requirements.router import needs_ccb, risk_score
from app.modules.scm.providers import keys_in

pytestmark = pytest.mark.asyncio(loop_scope="session")
NOW = dt.datetime.now(dt.UTC)


# ------------------------------------------------------------- pure logic --

async def test_risk_score_formula():
    assert risk_score(schema_change=False, api_breaking_change=False, security_impact="none", new_deps=0) == 0
    assert risk_score(schema_change=True, api_breaking_change=True, security_impact="none", new_deps=0) == 60
    assert risk_score(schema_change=True, api_breaking_change=True, security_impact="high", new_deps=9) == 100
    assert risk_score(schema_change=False, api_breaking_change=False, security_impact="low", new_deps=10) == 30
    assert needs_ccb(51, False) and needs_ccb(0, True) and not needs_ccb(50, False)


async def test_ccb_decision_rules():
    v = lambda *ds: [{"decision": d} for d in ds]  # noqa: E731
    assert decide("simple_majority", 3, v("approve")) is None
    assert decide("simple_majority", 3, v("approve", "approve")) == "approved"
    assert decide("simple_majority", 3, v("approve", "conditional")) == "conditionally_approved"
    assert decide("simple_majority", 3, v("reject", "reject")) == "rejected"
    assert decide("simple_majority", 3, v("approve", "reject")) is None
    assert decide("unanimous", 3, v("approve", "approve")) is None
    assert decide("unanimous", 3, v("approve", "approve", "approve")) == "approved"
    assert decide("unanimous", 3, v("approve", "reject")) == "rejected"
    assert decide("simple_majority", 3, [{"decision": "approve", "emergency": True}] * 2) is None


async def test_ticket_key_extraction():
    assert keys_in("feature/acme-12-fix-login", "Fixes CORE-7 and GLBX-3") == {"ACME-12", "CORE-7", "GLBX-3"}
    assert keys_in("nothing here", None) == set()


# ----------------------------------------------------------------- helpers --

async def _new(client, h, world, who="alice", title="Add SAML single sign-on", type_="enhancement", **extra):
    r = await client.post("/api/v1/tickets", headers=h(who),
                          json={"project_id": str(world.project), "title": title, "type": type_, **extra})
    assert r.status_code == 201, r.text
    return r.json()


async def _go(client, h, who, ref, to, expect=200, **f):
    r = await client.post(f"/api/v1/tickets/{ref}/transitions", headers=h(who), json={"to_status": to, **f})
    assert r.status_code == expect, f"{to}: {r.status_code} {r.text}"
    return r.json()


SPEC = {"technical_spec": "Add SAML 2.0 SP; new /saml/acs endpoint.", "affected_services": ["auth", "gateway"],
        "rollback_plan": "Feature flag off; revert migration 42.", "schema_change": True,
        "api_breaking_change": True, "security_impact": "medium", "new_third_party_deps": 1}


async def _to_analysis(client, h, world, **kw):
    t = await _new(client, h, world, **kw)
    await _go(client, h, "agent", t["id"], "triaged", severity="medium", priority="p3")
    await _go(client, h, "architect", t["id"], "in_analysis")
    return t


async def _to_ccb(client, h, world, window=None, **kw):
    t = await _to_analysis(client, h, world, **kw)
    await client.put(f"/api/v1/tickets/{t['id']}/estimates", headers=h("architect"),
                     json={"items": [{"discipline": "development", "hours": 40, "points": 8}]})
    spec = {**SPEC, "is_complete": True}
    if window:
        spec["deployment_window_start"], spec["deployment_window_end"] = window
    r = await client.put(f"/api/v1/tickets/{t['id']}/requirement", headers=h("architect"), json=spec)
    assert r.status_code == 200, r.text
    assert r.json()["routed_to_ccb"] is True
    q = (await client.get("/api/v1/ccb/queue", headers=h("ccb"))).json()
    review = next(x for x in q if x["ticket_id"] == t["id"])
    return t, review["review_id"]


# ------------------------------------------------------------ requirements --

async def test_requirement_risk_routes_to_ccb_and_is_internal(client, h, world):
    t = await _to_analysis(client, h, world)
    r = await client.put(f"/api/v1/tickets/{t['id']}/requirement", headers=h("architect"),
                         json={**SPEC, "is_complete": False})
    assert r.status_code == 200 and r.json()["spec"]["risk_score"] == 85 and r.json()["routed_to_ccb"] is False
    version = r.json()["spec"]["version"]
    # Optimistic lock
    stale = await client.put(f"/api/v1/tickets/{t['id']}/requirement", headers=h("architect"),
                             json={**SPEC, "version": version + 5})
    assert stale.status_code == 409
    # Incomplete analysis without rollback plan cannot be marked complete
    bad = await client.put(f"/api/v1/tickets/{t['id']}/requirement", headers=h("architect"),
                           json={**SPEC, "rollback_plan": "", "is_complete": True, "version": version})
    assert bad.status_code == 422
    est = await client.put(f"/api/v1/tickets/{t['id']}/estimates", headers=h("architect"), json={"items": [
        {"discipline": "development", "hours": 40, "points": 8}, {"discipline": "qa", "hours": 16, "points": 3}]})
    assert est.status_code == 200 and len(est.json()) == 2
    r = await client.put(f"/api/v1/tickets/{t['id']}/requirement", headers=h("architect"),
                         json={**SPEC, "is_complete": True, "version": version})
    assert r.json()["routed_to_ccb"] is True
    st = (await client.get(f"/api/v1/tickets/{t['id']}", headers=h("agent"))).json()
    assert st["status"] == "pending_ccb" and st["arch_risk_score"] == 85 and st["story_points"] == "11.0"
    # Customers can never see the analysis, risk or CCB data
    assert (await client.get(f"/api/v1/tickets/{t['id']}/requirement", headers=h("alice"))).status_code == 404
    c = (await client.get(f"/api/v1/tickets/{t['id']}", headers=h("alice"))).json()
    assert c["stage"] == "Under Review" and "arch_risk_score" not in c
    assert (await client.get("/api/v1/ccb/queue", headers=h("alice"))).status_code == 403
    # Developers cannot author specs
    r = await client.put(f"/api/v1/tickets/{t['id']}/requirement", headers=h("dev"), json=SPEC)
    assert r.status_code == 403
    # Locked while the CCB is reviewing it
    spec_now = (await client.get(f"/api/v1/tickets/{t['id']}/requirement", headers=h("architect"))).json()["spec"]
    r = await client.put(f"/api/v1/tickets/{t['id']}/requirement", headers=h("architect"),
                         json={**SPEC, "security_impact": "none", "version": spec_now["version"]})
    assert r.status_code == 409 and "locked" in r.json()["detail"]


# -------------------------------------------------------------------- CCB --

async def test_ccb_vote_engine_conditional_approval_and_customer_notice(client, h, world, owner):
    from app.worker import run_once
    t, rid = await _to_ccb(client, h, world)
    r = await client.post(f"/api/v1/ccb/reviews/{rid}/votes", headers=h("ccb"), json={"decision": "reject"})
    assert r.status_code == 422                                           # comment mandatory
    r = await client.post(f"/api/v1/ccb/reviews/{rid}/votes", headers=h("ccb"), json={"decision": "approve"})
    assert r.json()["review_status"] == "open"
    again = await client.post(f"/api/v1/ccb/reviews/{rid}/votes", headers=h("ccb"), json={"decision": "approve"})
    assert again.status_code == 409
    assert (await client.post(f"/api/v1/ccb/reviews/{rid}/votes", headers=h("dev"),
                              json={"decision": "approve"})).status_code == 403
    r = await client.post(f"/api/v1/ccb/reviews/{rid}/votes", headers=h("director"), json={
        "decision": "conditional", "comment": "OK with guardrails", "conditions": "Load test SSO before prod"})
    assert r.json()["review_status"] == "conditionally_approved"
    review = (await client.get(f"/api/v1/ccb/reviews/{rid}", headers=h("ccb"))).json()
    assert review["status"] == "conditionally_approved" and "Load test" in review["conditions"]
    assert len(review["votes"]) == 2
    # Votes are immutable even for the schema owner
    with pytest.raises(asyncpg.InsufficientPrivilegeError):
        await owner.execute("UPDATE ccb_votes SET decision = 'reject' WHERE review_id = $1", uuid.UUID(rid))
    # The approval unblocks pending_ccb -> assigned
    await _go(client, h, "ccb", t["id"], "assigned", assignee_id=str(world.users["dev"]))
    await run_once(with_sla=False)
    msgs = await owner.fetch("""SELECT n.subject, n.body FROM notifications n JOIN outbox_events e ON e.id = n.event_id
                                 WHERE e.event_type = 'ccb.approved' AND e.aggregate_id = $1 AND n.user_id = $2""",
                             uuid.UUID(t["id"]), world.users["andy_mgr"])
    assert msgs and "approved for implementation" in msgs[0]["subject"]
    assert all("risk" not in m["body"].lower() and "Load test" not in m["body"] for m in msgs)


async def test_ccb_freeze_window_blocks_decisive_approval(client, h, world):
    start = NOW + dt.timedelta(days=30)
    t, rid = await _to_ccb(client, h, world, window=[start.isoformat(), (start + dt.timedelta(hours=2)).isoformat()],
                           title="Change during quarter close")
    r = await client.post("/api/v1/ccb/freeze-windows", headers=h("director"), json={
        "name": "Q-end blackout", "starts_at": (start - dt.timedelta(days=1)).isoformat(),
        "ends_at": (start + dt.timedelta(days=1)).isoformat()})
    assert r.status_code == 201
    fid = r.json()["id"]
    try:
        q = (await client.get("/api/v1/ccb/queue", headers=h("ccb"))).json()
        assert next(x for x in q if x["review_id"] == rid)["freeze_conflict"]
        assert (await client.post(f"/api/v1/ccb/reviews/{rid}/votes", headers=h("ccb"),
                                  json={"decision": "approve"})).status_code == 201
        blocked = await client.post(f"/api/v1/ccb/reviews/{rid}/votes", headers=h("ccb2"), json={"decision": "approve"})
        assert blocked.status_code == 409 and "freeze" in blocked.json()["detail"].lower()
        r = await client.patch(f"/api/v1/ccb/reviews/{rid}", headers=h("director"),
                               json={"scheduled_deploy_at": (start + dt.timedelta(days=3)).isoformat()})
        assert r.status_code == 200 and r.json()["freeze_conflict"] is None
        # quorum cannot change once voting started
        assert (await client.patch(f"/api/v1/ccb/reviews/{rid}", headers=h("director"),
                                   json={"required_voters": 1})).status_code == 409
        ok = await client.post(f"/api/v1/ccb/reviews/{rid}/votes", headers=h("ccb2"), json={"decision": "approve"})
        assert ok.json()["review_status"] == "approved"
    finally:
        await client.delete(f"/api/v1/ccb/freeze-windows/{fid}", headers=h("director"))


async def test_ccb_emergency_dual_signoff(client, h, world):
    t, rid = await _to_ccb(client, h, world, title="Emergency hotfix for auth bypass")
    r = await client.post(f"/api/v1/ccb/reviews/{rid}/emergency", headers=h("admin"),
                          json={"justification": "Active exploitation of auth bypass in production"})
    assert r.status_code == 200 and r.json()["review_status"] == "open" and r.json()["awaiting"] == ["engineering_director"]
    again = await client.post(f"/api/v1/ccb/reviews/{rid}/emergency", headers=h("admin"),
                              json={"justification": "Active exploitation of auth bypass in production"})
    assert again.status_code == 409
    assert (await client.post(f"/api/v1/ccb/reviews/{rid}/emergency", headers=h("ccb"),
                              json={"justification": "I am not allowed to do this"})).status_code == 403
    r = await client.post(f"/api/v1/ccb/reviews/{rid}/emergency", headers=h("director"),
                          json={"justification": "Confirmed with security team; ship now"})
    assert r.json() == {"review_status": "approved", "emergency": True}
    review = (await client.get(f"/api/v1/ccb/reviews/{rid}", headers=h("ccb"))).json()
    assert review["is_emergency"] is True
    logs = (await client.get(f"/api/v1/audit-logs?entity_id={rid}", headers=h("auditor"))).json()
    assert {"ccb.emergency_signoff", "ccb.decision"} <= {e["action"] for e in logs}


async def test_ccb_rejection_and_withdrawal(client, h, world):
    t, rid = await _to_ccb(client, h, world, title="Risky rewrite")
    for who in ("ccb", "ccb2"):
        await client.post(f"/api/v1/ccb/reviews/{rid}/votes", headers=h(who),
                          json={"decision": "reject", "comment": "Too risky this quarter"})
    assert (await client.get(f"/api/v1/ccb/reviews/{rid}", headers=h("ccb"))).json()["status"] == "rejected"
    await _go(client, h, "ccb", t["id"], "assigned", expect=422, assignee_id=str(world.users["dev"]))
    # Send back for re-analysis: next entry opens a NEW review
    await _go(client, h, "ccb", t["id"], "in_analysis", reason="Rework the design")
    await _go(client, h, "architect", t["id"], "pending_ccb")
    hist = (await client.get(f"/api/v1/ccb/tickets/{t['id']}/reviews", headers=h("ccb"))).json()
    assert [x["status"] for x in hist] == ["rejected", "open"]
    # Leaving pending_ccb undecided withdraws the open review
    await _go(client, h, "ccb", t["id"], "in_analysis", reason="Scope changed")
    hist = (await client.get(f"/api/v1/ccb/tickets/{t['id']}/reviews", headers=h("ccb"))).json()
    assert [x["status"] for x in hist] == ["rejected", "withdrawn"]


# ------------------------------------------------- graph & hierarchy (DEV-02) --

async def test_dependency_graph_and_tenant_rule(client, h, world):
    epic = (await client.post("/api/v1/tickets", headers=h("architect"), json={
        "project_id": str(world.project), "title": "SSO platform epic", "type": "epic"})).json()
    req_a = await _new(client, h, world, title="SSO for Acme")
    req_b = await _new(client, h, world, who="bob", title="SSO for Globex")
    for req in (req_a, req_b):
        r = await client.post(f"/api/v1/tickets/{req['id']}/links", headers=h("architect"),
                              json={"target": epic["key"], "link_type": "implements"})
        assert r.status_code == 201, r.text
    r = await client.post(f"/api/v1/tickets/{req_a['id']}/links", headers=h("architect"),
                          json={"target": req_b["key"], "link_type": "relates_to"})
    assert r.status_code == 409 and "different customer" in r.json()["detail"]
    story = (await client.post("/api/v1/tickets", headers=h("architect"), json={
        "project_id": str(world.project), "title": "SAML ACS endpoint", "type": "story",
        "parent_id": epic["id"]})).json()
    g = (await client.get(f"/api/v1/tickets/{epic['id']}/graph", headers=h("architect"))).json()
    keys = {n["key"] for n in g["nodes"]}
    assert {epic["key"], req_a["key"], req_b["key"], story["key"]} <= keys
    assert {"implements", "parent_of"} <= {e["type"] for e in g["edges"]}
    # Staff scoped to Globex only: the vendor epic is outside their grant -> indistinguishable from absent
    assert (await client.get(f"/api/v1/tickets/{epic['id']}/graph", headers=h("scoped_agent"))).status_code == 404
    g3 = (await client.get(f"/api/v1/tickets/{req_b['id']}/graph", headers=h("scoped_agent"))).json()
    assert req_a["key"] not in {n["key"] for n in g3["nodes"]}
    assert (await client.get(f"/api/v1/tickets/{req_a['id']}/graph", headers=h("alice"))).status_code == 404


async def test_hierarchy_rules(client, h, world):
    mk = lambda title, type_, parent=None: client.post("/api/v1/tickets", headers=h("architect"), json={  # noqa: E731
        "project_id": str(world.project), "title": title, "type": type_, **({"parent_id": parent} if parent else {})})
    epic = (await mk("Billing epic", "epic")).json()
    story = (await mk("Invoices story", "story", epic["id"])).json()
    task = (await mk("Invoice API task", "task", story["id"])).json()
    assert (await mk("Sub", "subtask", task["id"])).status_code == 201
    assert (await mk("Bad sub", "subtask", epic["id"])).status_code == 422
    assert (await mk("Bad story", "story", task["id"])).status_code == 422
    assert (await mk("Nested epic", "epic", epic["id"])).status_code == 422
    req = await _new(client, h, world, title="Customer item")
    cur = (await client.get(f"/api/v1/tickets/{req['id']}", headers=h("agent"))).json()
    r = await client.patch(f"/api/v1/tickets/{req['id']}", headers=h("agent"),
                           json={"version": cur["version"], "parent_id": epic["id"]})
    assert r.status_code == 422 and "implements" in r.json()["detail"]


# ---------------------------------------------------- sprints, boards, metrics --

async def test_sprint_board_burndown_velocity(client, h, world, owner):
    start = dt.date.today() - dt.timedelta(days=3)
    r = await client.post(f"/api/v1/projects/{world.project}/sprints", headers=h("lead"), json={
        "name": f"Sprint {uuid.uuid4().hex[:4]}", "starts_on": start.isoformat(),
        "ends_on": (start + dt.timedelta(days=9)).isoformat()})
    assert r.status_code == 201
    sid = r.json()["id"]
    assert (await client.post(f"/api/v1/projects/{world.project}/sprints", headers=h("dev"), json={
        "name": "x", "starts_on": start.isoformat(), "ends_on": start.isoformat()})).status_code == 403
    stories = []
    for i, pts in enumerate((5, 3, 2)):
        s = (await client.post("/api/v1/tickets", headers=h("lead"), json={
            "project_id": str(world.project), "title": f"Story {i}", "type": "story", "story_points": pts})).json()
        r = await client.patch(f"/api/v1/tickets/{s['id']}", headers=h("lead"),
                               json={"version": s["version"], "sprint_id": sid})
        assert r.status_code == 200, r.text
        stories.append(s)
    assert (await client.post(f"/api/v1/sprints/{sid}/state", headers=h("lead"), json={"state": "active"})).status_code == 200
    # Simulate: story 0 done yesterday, story 1 in progress
    done_at = dt.datetime.combine(dt.date.today() - dt.timedelta(days=1), dt.time(12), tzinfo=dt.UTC)
    await owner.execute("UPDATE tickets SET status = 'resolved' WHERE id = $1", uuid.UUID(stories[0]["id"]))
    await owner.execute("""INSERT INTO ticket_transitions (ticket_id, organization_id, from_status, to_status, actor_id,
                           created_at) SELECT id, organization_id, 'in_progress', 'resolved', $2, $3 FROM tickets
                           WHERE id = $1""", uuid.UUID(stories[0]["id"]), world.users["dev"], done_at)
    await owner.execute("UPDATE tickets SET status = 'in_progress' WHERE id = $1", uuid.UUID(stories[1]["id"]))

    board = (await client.post(f"/api/v1/projects/{world.project}/boards", headers=h("lead"))).json()
    b = (await client.get(f"/api/v1/boards/{board['id']}", headers=h("dev"))).json()
    cols = {c["name"]: [x["key"] for x in c["cards"]] for c in b["columns"]}
    assert stories[1]["key"] in cols["In progress"] and stories[0]["key"] in cols["In review / QA"]
    assert stories[2]["key"] in cols["To do"]       # F-19: internal items start Triaged = planned, not started
    bad = await client.post(f"/api/v1/projects/{world.project}/boards", headers=h("lead"), json={
        "name": "Bad", "kind": "kanban", "columns": [{"name": "A", "statuses": ["in_progress"]},
                                                    {"name": "B", "statuses": ["in_progress"]}]})
    assert bad.status_code == 422

    bd = (await client.get(f"/api/v1/sprints/{sid}/burndown", headers=h("dev"))).json()
    assert bd["committed"] == 10.0
    series = {p["date"]: p["remaining"] for p in bd["series"]}
    assert series[start.isoformat()] == 10.0 and series[dt.date.today().isoformat()] == 5.0
    done = await client.post(f"/api/v1/sprints/{sid}/state", headers=h("lead"), json={"state": "completed"})
    assert done.json()["unfinished_returned_to_backlog"] == 2
    v = (await client.get(f"/api/v1/projects/{world.project}/velocity", headers=h("dev"))).json()
    assert v["sprints"][-1]["completed"] == 5.0
    assert (await client.post(f"/api/v1/sprints/{sid}/state", headers=h("lead"),
                              json={"state": "active"})).status_code == 422


async def test_epic_progress_rollup(client, h, world, owner):
    epic = (await client.post("/api/v1/tickets", headers=h("architect"), json={
        "project_id": str(world.project), "title": "Progress epic", "type": "epic"})).json()
    ids = []
    for pts in (3, 5):
        s = (await client.post("/api/v1/tickets", headers=h("architect"), json={
            "project_id": str(world.project), "title": "child", "type": "story", "parent_id": epic["id"],
            "story_points": pts})).json()
        ids.append(s["id"])
    await owner.execute("UPDATE tickets SET status = 'verified' WHERE id = $1", uuid.UUID(ids[1]))
    p = (await client.get(f"/api/v1/tickets/{epic['id']}/progress", headers=h("dev"))).json()
    assert p["items"] == 2 and p["done_items"] == 1 and p["percent"] == 62.5


# ------------------------------------------------------------ SCM webhooks --

def _gh(secret: str, event: str, payload: dict, delivery: str | None = None) -> tuple[bytes, dict]:
    body = json.dumps(payload).encode()
    sig = "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return body, {"X-GitHub-Event": event, "X-GitHub-Delivery": delivery or uuid.uuid4().hex,
                  "X-Hub-Signature-256": sig, "Content-Type": "application/json"}


async def test_github_webhooks_drive_dev04_dev05(client, h, world, owner):
    r = await client.post(f"/api/v1/projects/{world.project}/repositories", headers=h("lead"),
                          json={"provider": "github", "full_name": "vendor/core"})
    assert r.status_code == 201
    repo, secret = r.json()["id"], r.json()["webhook_secret"]
    assert "webhook_secret" not in (await client.get(f"/api/v1/projects/{world.project}/repositories",
                                                     headers=h("lead"))).text
    url = f"/api/v1/integrations/scm/{repo}"

    t = await _new(client, h, world, title="Login button misaligned", type_="defect")
    await _go(client, h, "agent", t["id"], "triaged", severity="low", priority="p4")
    await _go(client, h, "agent", t["id"], "assigned", assignee_id=str(world.users["dev"]))
    key = t["key"]

    # Bad signature / unknown repo are rejected identically
    body, hdr = _gh("wrong-secret", "create", {"ref_type": "branch", "ref": "x"})
    assert (await client.post(url, content=body, headers=hdr)).status_code == 401
    assert (await client.post(f"/api/v1/integrations/scm/{uuid.uuid4()}", content=body,
                              headers=hdr)).status_code == 401

    # DEV-04: branch named after the ticket (lower-case) -> in_progress
    body, hdr = _gh(secret, "create", {"ref_type": "branch", "ref": f"feature/{key.lower()}-align-button"},
                    delivery="d-1")
    r = await client.post(url, content=body, headers=hdr)
    assert r.status_code == 200 and f"{key}:in_progress" in r.json()["transitions"]
    assert (await client.post(url, content=body, headers=hdr)).json()["status"] == "duplicate"   # idempotent
    assert (await client.get(f"/api/v1/tickets/{key}", headers=h("dev"))).json()["status"] == "in_progress"

    # A key from another project is never linked through this repository
    other = await owner.fetchval("INSERT INTO projects (organization_id, key, name) VALUES ($1, 'OTHR', 'Other') "
                                 "RETURNING id", world.internal_org)
    await owner.execute("INSERT INTO project_customers VALUES ($1, $2)", other, world.org_a)
    foreign = await client.post("/api/v1/tickets", headers=h("alice"), json={"project_id": str(other), "title": "x"})
    fkey = foreign.json()["key"]

    sha = "a" * 40
    pr = {"number": 42, "title": f"{key}: align login button (also {fkey})", "html_url": "https://git/pr/42",
          "state": "open", "merged": False, "base": {"ref": "main"}, "head": {"ref": f"feature/{key.lower()}", "sha": sha}}
    body, hdr = _gh(secret, "pull_request", {"action": "opened", "pull_request": pr})
    r = (await client.post(url, content=body, headers=hdr)).json()
    assert r["linked"] == [f"{key}:pr#42:open"]                                   # foreign key ignored
    body, hdr = _gh(secret, "check_suite", {"action": "completed", "check_suite": {
        "head_sha": sha, "head_branch": pr["head"]["ref"], "conclusion": "success"}})
    assert f"{key}:ci:success" in (await client.post(url, content=body, headers=hdr)).json()["linked"]

    # DEV-05: merged + green CI, but no fix version yet -> internal note, still in progress
    body, hdr = _gh(secret, "pull_request", {"action": "closed", "pull_request": {**pr, "state": "closed",
                                                                                  "merged": True}})
    r = (await client.post(url, content=body, headers=hdr)).json()
    assert f"{key}:awaiting_fix_version" in r["transitions"]
    notes = (await client.get(f"/api/v1/tickets/{key}/comments", headers=h("dev"))).json()
    assert any("fix version" in n["content"] and n["audience"] == "internal" for n in notes)
    assert "fix version" not in (await client.get(f"/api/v1/tickets/{key}/comments", headers=h("alice"))).text

    cur = (await client.get(f"/api/v1/tickets/{key}", headers=h("dev"))).json()
    await client.patch(f"/api/v1/tickets/{key}", headers=h("dev"), json={"version": cur["version"],
                                                                        "fix_version": "2.5.0"})
    body, hdr = _gh(secret, "check_suite", {"action": "completed", "check_suite": {
        "head_sha": sha, "head_branch": pr["head"]["ref"], "conclusion": "success"}})
    r = (await client.post(url, content=body, headers=hdr)).json()
    assert f"{key}:resolved" in r["transitions"]
    st = (await client.get(f"/api/v1/tickets/{key}", headers=h("dev"))).json()
    assert st["status"] == "resolved" and st["resolution_code"] == "fixed"
    links = (await client.get(f"/api/v1/tickets/{key}/scm-links", headers=h("dev"))).json()
    assert {(x["kind"], x["state"] or "", x["ci_status"] or "") for x in links} >= {
        ("branch", "", ""), ("pull_request", "merged", "success")}
    assert (await client.get(f"/api/v1/tickets/{key}/scm-links", headers=h("alice"))).status_code == 404
    hist = (await client.get(f"/api/v1/tickets/{key}/transitions", headers=h("dev"))).json()
    assert "DEV-05" in hist[-1]["reason"]


async def test_gitlab_token_and_commit_links(client, h, world):
    r = await client.post(f"/api/v1/projects/{world.project}/repositories", headers=h("lead"),
                          json={"provider": "gitlab", "full_name": "vendor/core-gl"})
    repo, secret = r.json()["id"], r.json()["webhook_secret"]
    t = await _new(client, h, world, title="Typo in footer", type_="defect")
    payload = {"ref": "refs/heads/main", "before": "1" * 40, "commits": [
        {"id": "b" * 40, "message": f"fix: footer typo ({t['key']})\n\nlong body", "url": "https://gl/c/b"}]}
    hdr = {"X-Gitlab-Event": "Push Hook", "X-Gitlab-Event-UUID": uuid.uuid4().hex, "X-Gitlab-Token": "nope"}
    assert (await client.post(f"/api/v1/integrations/scm/{repo}", json=payload, headers=hdr)).status_code == 401
    hdr["X-Gitlab-Token"] = secret
    r = await client.post(f"/api/v1/integrations/scm/{repo}", json=payload, headers=hdr)
    assert r.status_code == 200 and r.json()["linked"] == [f"{t['key']}:commit:bbbbbbbb"]
