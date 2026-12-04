"""Phase 2 integration: SLA clocks, triage, duplicates, attachments, notifications, webhooks."""

from __future__ import annotations

import datetime as dt
import uuid

import pytest

from app.modules.notifications.delivery import sign

pytestmark = pytest.mark.asyncio(loop_scope="session")

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64


@pytest.fixture(scope="session")
async def policies(client, h):
    """24x7 policies for 'standard' tier: p3 = 60/480 min, p1 = 15/120 min."""
    for pri, fr, res in (("p3", 60, 480), ("p1", 15, 120)):
        r = await client.post("/api/v1/sla/policies", headers=h("manager_support"), json={
            "name": f"std-{pri}", "tenant_tier": "standard", "priority": pri,
            "first_response_minutes": fr, "resolution_minutes": res})
        assert r.status_code == 201, r.text
    return True


async def _new(client, h, world, who="alice", title="Dashboard shows wrong totals", **kw):
    r = await client.post("/api/v1/tickets", headers=h(who),
                          json={"project_id": str(world.project), "title": title, "type": "defect", **kw})
    assert r.status_code == 201, r.text
    return r.json()


async def _sla(client, h, who, tid):
    r = await client.get(f"/api/v1/tickets/{tid}/sla", headers=h(who))
    assert r.status_code == 200, r.text
    return {c["kind"]: c for c in r.json()}


# ------------------------------------------------------------------ SLA ----

async def test_sla_policy_validation_and_permissions(client, h):
    r = await client.post("/api/v1/sla/policies", headers=h("agent"), json={
        "name": "x", "tenant_tier": "standard", "priority": "p2", "first_response_minutes": 5,
        "resolution_minutes": 10})
    assert r.status_code == 403
    r = await client.post("/api/v1/sla/calendars", headers=h("manager_support"), json={
        "name": "bad", "timezone": "Mars/Olympus", "working_hours": {"mon": [["09:00", "17:00"]]}})
    assert r.status_code == 422
    r = await client.post("/api/v1/sla/calendars", headers=h("manager_support"), json={
        "name": "London 9-5", "timezone": "Europe/London",
        "working_hours": {"mon": [["09:00", "17:00"]], "fri": [["09:00", "17:00"]]}})
    assert r.status_code == 201


async def test_clocks_start_on_create_and_customer_view_is_limited(client, h, world, policies):
    t = await _new(client, h, world)
    staff = await _sla(client, h, "agent", t["id"])
    assert set(staff) == {"first_response", "resolution"}
    assert staff["first_response"]["target_seconds"] == 3600 and staff["resolution"]["status"] == "running"
    mgr = (await client.get(f"/api/v1/tickets/{t['id']}/sla", headers=h("andy_mgr"))).json()
    assert all(set(c) == {"kind", "due_at", "paused", "met", "breached"} for c in mgr)
    # End-users without report.read: indistinguishable from absence
    assert (await client.get(f"/api/v1/tickets/{t['id']}/sla", headers=h("alice"))).status_code == 404
    # Internal work items have no SLA
    r = await client.post("/api/v1/tickets", headers=h("dev"), json={
        "project_id": str(world.project), "title": "Refactor", "type": "task"})
    assert (await _sla(client, h, "dev", r.json()["id"])) == {}


async def test_first_response_stops_on_public_reply_not_internal_note(client, h, world, policies):
    t = await _new(client, h, world)
    await client.post(f"/api/v1/tickets/{t['id']}/comments", headers=h("agent"),
                      json={"content": "checking logs", "audience": "internal"})
    assert (await _sla(client, h, "agent", t["id"]))["first_response"]["status"] == "running"
    await client.post(f"/api/v1/tickets/{t['id']}/comments", headers=h("agent"),
                      json={"content": "Thanks, we're on it", "audience": "public"})
    c = await _sla(client, h, "agent", t["id"])
    assert c["first_response"]["status"] == "met" and c["resolution"]["status"] == "running"


async def test_e2e_10_pause_on_waiting_and_resume_on_customer_reply(client, h, world, owner, policies):
    t = await _new(client, h, world)
    tid = uuid.UUID(t["id"])
    before = await _sla(client, h, "agent", t["id"])
    due_before = dt.datetime.fromisoformat(before["resolution"]["due_at"])
    r = await client.post(f"/api/v1/tickets/{t['id']}/transitions", headers=h("agent"),
                          json={"to_status": "waiting_for_reporter", "reason": "Which browser are you using?"})
    assert r.status_code == 200, r.text
    paused = await _sla(client, h, "agent", t["id"])
    assert paused["resolution"]["paused"] is True and paused["resolution"]["due_at"] is None
    # The public question was the first response
    assert paused["first_response"]["status"] == "met"
    # Simulate: ticket opened 3 h ago, of which the last 2 h were spent waiting for the reporter
    await owner.execute("UPDATE sla_clocks SET started_at = started_at - interval '3 hours' WHERE ticket_id = $1", tid)
    await owner.execute("""UPDATE sla_pauses SET paused_at = paused_at - interval '2 hours'
                            WHERE clock_id IN (SELECT id FROM sla_clocks WHERE ticket_id = $1)""", tid)
    # Customer replies -> auto-resume to the previous state (new -> triaged)
    r = await client.post(f"/api/v1/tickets/{t['id']}/comments", headers=h("alice"), json={"content": "Firefox 140"})
    assert r.status_code == 201
    st = (await client.get(f"/api/v1/tickets/{t['id']}", headers=h("agent"))).json()
    assert st["status"] == "triaged"
    resumed = await _sla(client, h, "agent", t["id"])
    res = resumed["resolution"]
    assert res["status"] == "running"
    assert 3590 <= res["elapsed_seconds"] <= 3700            # 3 h open - 2 h paused = 1 h counted
    remaining = dt.datetime.fromisoformat(res["due_at"]) - dt.datetime.now(dt.UTC)
    assert dt.timedelta(hours=6, minutes=58) < remaining < dt.timedelta(hours=7, minutes=1)   # 8 h target - 1 h
    assert due_before is not None
    assert st["sla_due_at"] is not None


async def test_priority_change_recomputes_targets(client, h, world, policies):
    t = await _new(client, h, world)
    r = await client.post(f"/api/v1/tickets/{t['id']}/transitions", headers=h("agent"),
                          json={"to_status": "triaged", "severity": "critical", "priority": "p1"})
    assert r.status_code == 200
    c = await _sla(client, h, "agent", t["id"])
    assert c["resolution"]["target_seconds"] == 7200 and c["first_response"]["target_seconds"] == 900


async def test_resolution_clock_stops_and_reopen_continues(client, h, world, policies):
    t = await _new(client, h, world)
    await client.post(f"/api/v1/tickets/{t['id']}/transitions", headers=h("agent"),
                      json={"to_status": "rejected", "reason": "Works as designed"})
    c = await _sla(client, h, "agent", t["id"])
    assert c["resolution"]["status"] == "met" and c["resolution"]["stopped_at"]
    r = await client.post(f"/api/v1/tickets/{t['id']}/transitions", headers=h("andy_mgr"),
                          json={"to_status": "reopened", "reason": "Design changed"})
    assert r.status_code == 200
    assert (await _sla(client, h, "agent", t["id"]))["resolution"]["status"] == "running"


async def test_escalations_fire_once_per_threshold(client, h, world, owner, policies):
    from app.core.db import SYSTEM_CONTEXT, unit_of_work
    from app.modules.sla import service as sla
    t = await _new(client, h, world, title="Escalation probe")
    tid = uuid.UUID(t["id"])
    await owner.execute("UPDATE sla_clocks SET started_at = started_at - interval '35 minutes' WHERE ticket_id = $1",
                        tid)
    now = dt.datetime.now(dt.UTC)
    async with unit_of_work(SYSTEM_CONTEXT) as db:
        await sla.tick(db, now)
    async with unit_of_work(SYSTEM_CONTEXT) as db:
        await sla.tick(db, now)                   # repeat: must not double-fire
    fired = await owner.fetch("""SELECT c.kind::text, e.threshold_pct FROM sla_escalations e
                                  JOIN sla_clocks c ON c.id = e.clock_id WHERE c.ticket_id = $1""", tid)
    assert sorted((r[0], r[1]) for r in fired) == [("first_response", 50)]   # unassigned -> TRI-05
    await owner.execute("UPDATE sla_clocks SET started_at = started_at - interval '30 minutes' WHERE ticket_id = $1",
                        tid)
    async with unit_of_work(SYSTEM_CONTEXT) as db:
        await sla.tick(db, dt.datetime.now(dt.UTC))
    fired = await owner.fetch("""SELECT c.kind::text, e.threshold_pct FROM sla_escalations e
                                  JOIN sla_clocks c ON c.id = e.clock_id WHERE c.ticket_id = $1""", tid)
    assert {(r[0], r[1]) for r in fired} == {("first_response", 50), ("first_response", 75),
                                             ("first_response", 100)}
    c = await _sla(client, h, "agent", t["id"])
    assert c["first_response"]["status"] == "breached_running" and c["first_response"]["breached_at"]
    n = await owner.fetchval("SELECT count(*) FROM outbox_events WHERE event_type = 'sla.threshold' "
                             "AND aggregate_id = $1", tid)
    assert n == 3


# --------------------------------------------------------------- triage ----

async def test_triage_queue_order_scope_and_suggestion(client, h, world, policies):
    await _new(client, h, world, title="Queue item A")
    await _new(client, h, world, who="bob", title="Queue item B")
    assert (await client.get("/api/v1/triage/queue", headers=h("alice"))).status_code == 403
    q = (await client.get("/api/v1/triage/queue?limit=100", headers=h("agent"))).json()
    dues = [i["sla_due_at"] for i in q if i["sla_due_at"]]
    assert dues == sorted(dues)
    assert {"organization_name", "tenant_tier", "suggested_priority"} <= q[0].keys()
    scoped = (await client.get("/api/v1/triage/queue?limit=100", headers=h("scoped_agent"))).json()
    assert scoped and {i["organization_id"] for i in scoped} == {str(world.org_b)}


async def test_suggested_priority_matrix():
    from app.models import Severity
    from app.modules.triage.router import suggest_priority
    assert suggest_priority(Severity.critical, "standard").value == "p1"
    assert suggest_priority(Severity.low, "enterprise").value == "p3"
    assert suggest_priority(None, "standard") is None


async def test_duplicate_suggestions_stay_in_tenant(client, h, world):
    a = await _new(client, h, world, title="Invoice PDF export times out")
    await _new(client, h, world, title="Invoice PDF export timing out on large files")
    await _new(client, h, world, who="bob", title="Invoice PDF export times out for Globex")
    cands = (await client.get(f"/api/v1/tickets/{a['id']}/duplicates", headers=h("agent"))).json()
    assert cands and all(c["key"].startswith("ACME-") for c in cands)
    assert all(c["id"] != a["id"] for c in cands)
    # Portal pre-submit suggestion: customer only sees own items, with stage not status
    sim = (await client.post("/api/v1/tickets/similar", headers=h("bob"),
                             json={"title": "Invoice PDF export times out"})).json()
    assert sim and all(s["key"].startswith("GLBX-") and "stage" in s and "status" not in s for s in sim)
    assert (await client.get(f"/api/v1/tickets/{a['id']}/duplicates", headers=h("alice"))).status_code == 403


# ---------------------------------------------------------- attachments ----

async def test_attachment_upload_download_and_isolation(client, h, world):
    t = await _new(client, h, world)
    r = await client.post(f"/api/v1/tickets/{t['id']}/attachments", headers=h("alice"),
                          files={"file": ("../../etc/screen shot.png", PNG, "image/png")})
    assert r.status_code == 201, r.text
    att = r.json()
    assert att["file_name"] == "screen shot.png" and "storage_key" not in att
    d = await client.get(f"/api/v1/attachments/{att['id']}/download", headers=h("alice"))
    assert d.status_code == 200 and d.content == PNG
    assert d.headers["content-disposition"].startswith("attachment")
    assert d.headers["x-content-type-options"] == "nosniff"
    # SEC-T07: no auth, other tenant, other end-user in same org
    assert (await client.get(f"/api/v1/attachments/{att['id']}/download")).status_code == 401
    assert (await client.get(f"/api/v1/attachments/{att['id']}/download", headers=h("bob"))).status_code == 404
    assert (await client.get(f"/api/v1/attachments/{att['id']}/download", headers=h("amy"))).status_code == 404
    assert (await client.get(f"/api/v1/attachments/{att['id']}/download", headers=h("agent"))).status_code == 200


async def test_internal_attachments_hidden_from_customers(client, h, world):
    t = await _new(client, h, world)
    r = await client.post(f"/api/v1/tickets/{t['id']}/attachments", headers=h("agent"),
                          files={"file": ("heap.txt", b"internal heap dump", "text/plain")})
    assert r.status_code == 422                                   # audience required for staff
    r = await client.post(f"/api/v1/tickets/{t['id']}/attachments", headers=h("agent"),
                          data={"audience": "internal"}, files={"file": ("heap.txt", b"internal dump", "text/plain")})
    assert r.status_code == 201
    aid = r.json()["id"]
    assert (await client.get(f"/api/v1/tickets/{t['id']}/attachments", headers=h("alice"))).json() == []
    assert (await client.get(f"/api/v1/attachments/{aid}/download", headers=h("alice"))).status_code == 404
    staff = (await client.get(f"/api/v1/tickets/{t['id']}/attachments", headers=h("agent"))).json()
    assert staff[0]["audience"] == "internal"
    r = await client.post(f"/api/v1/tickets/{t['id']}/attachments", headers=h("alice"),
                          data={"audience": "internal"}, files={"file": ("a.txt", b"x", "text/plain")})
    assert r.status_code == 422


@pytest.mark.parametrize("name,data", [
    ("evil.exe", b"MZ\x90\x00binary"),
    ("page.html", b"<html><script>alert(1)</script></html>"),
    ("fake.png", b"%PDF-1.7 not a png"),
    ("image.svg", b"<svg onload=alert(1)>"),
    ("bin.txt", b"text\x00with nul"),
])
async def test_attachment_type_allowlist(client, h, world, name, data):
    t = await _new(client, h, world, title="upload probe")
    r = await client.post(f"/api/v1/tickets/{t['id']}/attachments", headers=h("alice"),
                          files={"file": (name, data, "image/png")})
    assert r.status_code == 422


# ------------------------------------------------- notifications / webhooks --

async def test_notifications_are_audience_scoped_and_idempotent(client, h, world, owner):
    from app.worker import run_once
    t = await _new(client, h, world, title="Notify probe")
    tid = uuid.UUID(t["id"])
    await client.post(f"/api/v1/tickets/{t['id']}/transitions", headers=h("agent"),
                      json={"to_status": "triaged", "severity": "low", "priority": "p3"})
    await client.post(f"/api/v1/tickets/{t['id']}/transitions", headers=h("agent"),
                      json={"to_status": "assigned", "assignee_id": str(world.users["dev"])})
    await client.post(f"/api/v1/tickets/{t['id']}/comments", headers=h("agent"),
                      json={"content": "SECRET-ROOT-CAUSE in ledger", "audience": "internal"})
    await client.post(f"/api/v1/tickets/{t['id']}/comments", headers=h("agent"),
                      json={"content": "We have a fix planned", "audience": "public"})
    await run_once(with_sla=False)

    rows = await owner.fetch("""SELECT n.user_id, n.channel::text, n.subject, n.body, n.status::text
                                  FROM notifications n JOIN outbox_events e ON e.id = n.event_id
                                 WHERE e.aggregate_id = $1""", tid)
    alice = [r for r in rows if r["user_id"] == world.users["alice"]]
    dev = [r for r in rows if r["user_id"] == world.users["dev"]]
    assert alice and dev
    assert all("SECRET" not in (r["body"] + r["subject"]) for r in alice)        # NOT-02
    assert all("ledger" not in r["body"] and "dev" not in r["body"].lower().split() for r in alice)
    assert any("internal note" in r["subject"].lower() for r in dev)
    assert not any(r["user_id"] == world.users["bob"] for r in rows)              # other tenant
    assert {r["status"] for r in alice if r["channel"] == "email"} == {"suppressed"}  # no SMTP in tests
    # Idempotent re-dispatch
    count = len(rows)
    await owner.execute("UPDATE outbox_events SET dispatched_at = NULL WHERE aggregate_id = $1", tid)
    await run_once(with_sla=False)
    assert await owner.fetchval("""SELECT count(*) FROM notifications n JOIN outbox_events e ON e.id = n.event_id
                                    WHERE e.aggregate_id = $1""", tid) == count
    # In-app API returns only own notifications and can mark read
    mine = (await client.get("/api/v1/notifications?unread_only=true", headers=h("alice"))).json()
    assert mine and all("SECRET" not in n["body"] for n in mine)
    nid = mine[0]["id"]
    assert (await client.post(f"/api/v1/notifications/{nid}/read", headers=h("alice"))).status_code == 204
    assert (await client.post(f"/api/v1/notifications/{nid}/read", headers=h("bob"))).status_code == 404


async def test_webhook_subscription_rules_signing_and_ssrf(client, h, world, owner):
    from app.worker import run_once
    r = await client.post("/api/v1/webhooks", headers=h("admin"), json={
        "url": "https://hooks.example.com/x", "events": ["note.created"], "organization_id": str(world.org_a)})
    assert r.status_code == 422                                      # internal event to a customer
    r = await client.post("/api/v1/webhooks", headers=h("admin"), json={
        "url": "http://hooks.example.com/x", "events": ["ticket.created"]})
    assert r.status_code == 422                                      # https only
    r = await client.post("/api/v1/webhooks", headers=h("admin"), json={
        "url": "https://127.0.0.1:9/hook", "events": ["ticket.created"]})
    assert r.status_code == 201 and r.json()["signing_secret"].startswith("whsec_")
    assert "signing_secret" not in (await client.get("/api/v1/webhooks", headers=h("admin"))).text
    await _new(client, h, world, title="Webhook probe")
    await run_once(with_sla=False)
    row = await owner.fetchrow("""SELECT status::text, last_error, body FROM webhook_deliveries
                                   WHERE subscription_id = $1 ORDER BY created_at DESC LIMIT 1""",
                               uuid.UUID(r.json()["id"]))
    assert row["status"] == "failed" and "non-public" in row["last_error"]   # SSRF guard
    assert "title" not in row["body"]                                         # minimal payload
    sig = sign("whsec_test", b'{"a":1}', ts=1700000000)
    assert sig == "t=1700000000,v1=" + __import__("hmac").new(
        b"whsec_test", b'1700000000.{"a":1}', "sha256").hexdigest()
