"""Phase 9: service desk (preferences, canned responses, CSAT, knowledge base, e-mail-to-ticket) and AI assistance."""

from __future__ import annotations

import pytest

pytestmark = pytest.mark.asyncio(loop_scope="session")


async def _drain():
    from app.core.db import SYSTEM_CONTEXT, unit_of_work
    from app.modules.notifications.dispatcher import process_outbox
    for _ in range(50):
        async with unit_of_work(SYSTEM_CONTEXT) as db:
            if await process_outbox(db, batch=200) == 0:
                break


async def test_notification_preferences(client, h, world, owner):
    prefs = (await client.get("/api/v1/auth/me/notification-preferences", headers=h("dev2"))).json()
    assert {p["category"] for p in prefs} == {"replies", "status", "mentions", "sla", "ccb"} and all(p["email"] for p in prefs)
    r = await client.put("/api/v1/auth/me/notification-preferences", headers=h("dev2"), json={"replies": False})
    assert next(p for p in r.json() if p["category"] == "replies")["email"] is False
    assert (await client.put("/api/v1/auth/me/notification-preferences", headers=h("dev2"),
                             json={"invites": False})).status_code == 422
    s = (await client.post("/api/v1/tickets", headers=h("lead"), json={
        "project_id": str(world.project), "title": "P9 prefs story", "type": "story"})).json()
    await client.put(f"/api/v1/tickets/{s['key']}/watch", headers=h("dev2"))
    await client.post(f"/api/v1/tickets/{s['key']}/comments", headers=h("lead"),
                      json={"content": "a plain note", "audience": "internal"})
    await client.post(f"/api/v1/tickets/{s['key']}/comments", headers=h("lead"), json={
        "content": "@Dev2 please look", "audience": "internal", "mentions": [str(world.users["dev2"])]})
    await _drain()
    rows = await owner.fetch("""SELECT channel::text AS ch, subject FROM notifications
                                WHERE user_id = $1 AND subject LIKE $2""", world.users["dev2"], f"[{s['key']}]%")
    got = {(r["ch"], "mention" if "mentioned" in r["subject"] else "note") for r in rows}
    assert ("in_app", "note") in got and ("email", "note") not in got        # e-mail off, in-app kept
    assert ("email", "mention") in got                                         # other categories unaffected


async def test_canned_responses(client, h, world):
    body = {"title": "Need more info", "audience": "public",
            "body": "Hello {{customer_name}}, about {{ticket_key}} ({{ticket_title}}): could you share logs? {{agent_name}} {{unknown}}"}
    assert (await client.post("/api/v1/canned-responses", headers=h("dev"), json=body)).status_code == 403
    cid = (await client.post("/api/v1/canned-responses", headers=h("agent"), json=body)).json()["id"]
    other = await client.post("/api/v1/canned-responses", headers=h("lead"), json={
        **body, "title": "Project only", "audience": "internal", "project_id": str(world.project)})
    assert other.status_code == 201
    listed = (await client.get(f"/api/v1/canned-responses?project_id={world.project}", headers=h("dev"))).json()
    assert {"Need more info", "Project only"} <= {c["title"] for c in listed}
    t = (await client.post("/api/v1/tickets", headers=h("alice"), json={
        "project_id": str(world.project), "title": "Export fails"})).json()
    r = (await client.post(f"/api/v1/canned-responses/{cid}/render?ticket={t['key']}", headers=h("agent"))).json()
    assert r["audience"] == "public"
    assert r["body"].startswith("Hello Alice, about ") and t["key"] in r["body"] and "(Export fails)" in r["body"]
    assert "Agent" in r["body"] and "{{unknown}}" in r["body"]                 # unknown placeholders stay visible
    assert (await client.get("/api/v1/canned-responses", headers=h("alice"))).status_code == 404
    off = await client.put(f"/api/v1/canned-responses/{cid}", headers=h("agent"), json={**body, "is_active": False})
    assert off.status_code == 200
    assert cid not in {c["id"] for c in (await client.get("/api/v1/canned-responses", headers=h("dev"))).json()}


async def test_csat(client, h, world, owner):
    import uuid as _uuid

    from app.core.db import SYSTEM_CONTEXT, unit_of_work
    from app.modules.notifications.dispatcher import build_messages
    t = (await client.post("/api/v1/tickets", headers=h("alice"), json={
        "project_id": str(world.project), "title": "CSAT test request"})).json()
    k = t["key"]
    early = await client.put(f"/api/v1/tickets/{k}/satisfaction", headers=h("alice"), json={"rating": 5})
    assert early.status_code == 422                                               # not closed yet
    await owner.execute("UPDATE tickets SET status = 'closed', closed_at = now() WHERE key = $1", k)
    assert (await client.get(f"/api/v1/tickets/{k}/satisfaction", headers=h("alice"))).json()["can_rate"] is True
    assert (await client.put(f"/api/v1/tickets/{k}/satisfaction", headers=h("agent"), json={"rating": 5})).status_code == 403
    assert (await client.put(f"/api/v1/tickets/{k}/satisfaction", headers=h("andy_mgr"), json={"rating": 5})).status_code == 403
    assert (await client.get(f"/api/v1/tickets/{k}/satisfaction", headers=h("bob"))).status_code == 404
    r = await client.put(f"/api/v1/tickets/{k}/satisfaction", headers=h("alice"), json={"rating": 2, "comment": "slow"})
    assert r.status_code == 200 and r.json()["rating"]["rating"] == 2
    staff_view = (await client.get(f"/api/v1/tickets/{k}/satisfaction", headers=h("agent"))).json()
    assert staff_view["rating"]["comment"] == "slow" and staff_view["can_rate"] is False
    await _drain()
    low = await owner.fetchval("SELECT count(*) FROM notifications WHERE user_id = $1 AND subject LIKE $2",
                               world.users["manager_support"], f"[{k}] Low satisfaction rating%")
    assert low >= 1
    dash = (await client.get("/api/v1/reports/dashboard?days=30", headers=h("andy_mgr"))).json()
    assert dash["csat"]["responses"] >= 1 and dash["csat"]["average"] is not None
    # Survey e-mail when a request reaches Released
    tid = _uuid.UUID(t["id"])
    async with unit_of_work(SYSTEM_CONTEXT) as db:
        await db.execute(__import__("sqlalchemy").text("UPDATE tickets SET status = 'released' WHERE id = :i"), {"i": tid})
        msgs = await build_messages(db, {"id": _uuid.uuid4(), "event_type": "ticket.transitioned", "aggregate_type": "ticket",
                                         "aggregate_id": tid, "organization_id": world.org_a,
                                         "payload": {"from": "verified", "to": "released"}})
    survey = [m for m, _ in msgs if "How did we do" in m.subject]
    assert survey and survey[0].user_id == world.users["alice"] and survey[0].channels == ("email",)
    assert "#rate" in survey[0].body


async def test_knowledge_base(client, h, world, owner, app_conn):
    import uuid as _uuid
    art = {"title": "Reset your API key", "body": "Go to **Settings** and rotate the key.", "audience": "public",
           "status": "draft", "project_id": str(world.project), "tags": ["api", "security"]}
    assert (await client.post("/api/v1/kb/articles", headers=h("dev"), json=art)).status_code == 403
    assert (await client.post("/api/v1/kb/articles", headers=h("alice"), json=art)).status_code == 404
    aid = (await client.post("/api/v1/kb/articles", headers=h("agent"), json=art)).json()["id"]
    iid = (await client.post("/api/v1/kb/articles", headers=h("agent"), json={
        **art, "title": "Internal: rotate key in vault", "audience": "internal", "status": "published"})).json()["id"]
    assert (await client.get(f"/api/v1/kb/articles/{aid}", headers=h("alice"))).status_code == 404       # draft
    pub = await client.put(f"/api/v1/kb/articles/{aid}", headers=h("agent"), json={**art, "status": "published"})
    assert pub.json()["version"] == 2
    got = (await client.get(f"/api/v1/kb/articles/{aid}", headers=h("alice"))).json()
    assert got["title"] == "Reset your API key" and "rotate the key" in got["body"]
    titles = {a["title"] for a in (await client.get("/api/v1/kb/articles?q=api key", headers=h("alice"))).json()}
    assert "Reset your API key" in titles and not any("Internal" in x for x in titles)
    assert (await client.get(f"/api/v1/kb/articles/{iid}", headers=h("alice"))).status_code == 404       # internal
    sug = (await client.get(f"/api/v1/kb/suggest?q=how do I reset my api key&project_id={world.project}",
                            headers=h("alice"))).json()
    assert sug and sug[0]["title"] == "Reset your API key"
    # Product not subscribed by the customer's organisation
    pid = _uuid.uuid4()
    await owner.execute("INSERT INTO projects (id, organization_id, key, name) VALUES ($1, $2, 'KBX', 'KB other')",
                        pid, world.internal_org)
    await owner.execute("INSERT INTO project_customers (project_id, organization_id) VALUES ($1, $2)", pid, world.org_b)
    oid = (await client.post("/api/v1/kb/articles", headers=h("agent"), json={
        **art, "title": "Globex-only product guide", "status": "published", "project_id": str(pid)})).json()["id"]
    assert (await client.get(f"/api/v1/kb/articles/{oid}", headers=h("alice"))).status_code == 404
    assert (await client.get(f"/api/v1/kb/articles/{oid}", headers=h("bob"))).status_code == 200
    async with app_conn.transaction():                               # database wall: RLS alone hides it from Acme
        await app_conn.execute("SELECT set_config('app.principal_kind', 'customer', true), "
                               "set_config('app.tenant_id', $1, true)", str(world.org_a))
        visible = {r["title"] for r in await app_conn.fetch("SELECT title FROM kb_articles")}
        assert "Globex-only product guide" not in visible and "Internal: rotate key in vault" not in visible
        assert "Reset your API key" in visible
    # Revisions, feedback, views
    revs = (await client.get(f"/api/v1/kb/articles/{aid}/revisions", headers=h("dev"))).json()
    assert [r["version"] for r in revs] == [2, 1]
    await client.post(f"/api/v1/kb/articles/{aid}/feedback", headers=h("alice"), json={"helpful": True})
    row = await owner.fetchrow("SELECT views, helpful_yes FROM kb_articles WHERE id = $1", _uuid.UUID(aid))
    assert row["views"] >= 1 and row["helpful_yes"] == 1
    # Linking: the customer sees public links only
    t = (await client.post("/api/v1/tickets", headers=h("alice"), json={
        "project_id": str(world.project), "title": "Cannot find where to reset key"})).json()
    for a_ in (aid, iid):
        assert (await client.post(f"/api/v1/tickets/{t['key']}/kb-links", headers=h("agent"),
                                  json={"article_id": a_})).status_code == 201
    assert [x["title"] for x in (await client.get(f"/api/v1/tickets/{t['key']}/kb-links", headers=h("alice"))).json()] == \
        ["Reset your API key"]
    assert len((await client.get(f"/api/v1/tickets/{t['key']}/kb-links", headers=h("agent"))).json()) == 2
    assert (await client.post(f"/api/v1/tickets/{t['key']}/kb-links", headers=h("alice"),
                              json={"article_id": aid})).status_code == 404


async def test_email_to_ticket(client, h, world, owner, monkeypatch):
    import base64 as _b64
    import json as _json
    import time as _time
    import uuid as _uuid

    from pydantic import SecretStr

    from app.core.config import get_settings
    from app.modules.notifications.delivery import sign
    url = "/api/v1/integrations/mail/inbound"

    def post(msg: dict, secret: str = "inbound-s3cret", ts: int | None = None):
        body = _json.dumps(msg).encode()
        return client.post(url, content=body, headers={"Content-Type": "application/json",
                                                       "X-CSLMS-Signature": sign(secret, body, ts)})

    def mail(**kw):
        return {"message_id": f"<{_uuid.uuid4()}@mail.test>", "from": "Alice <alice@test.local>",
                "to": "support@vendor.test", "subject": "Printer queue stuck", "dkim": "pass",
                "text": "The queue is stuck since 9am.\n\nOn Mon, Bob wrote:\n> old text", **kw}

    assert (await post(mail())).status_code == 404                                  # disabled until a secret is set
    s = get_settings()
    monkeypatch.setattr(s, "inbound_mail_secret", SecretStr("inbound-s3cret"))
    monkeypatch.setattr(s, "inbound_default_project", "CORE")
    assert (await post(mail(), secret="wrong")).status_code == 401
    assert (await post(mail(), ts=int(_time.time()) - 3600)).status_code == 401     # replayed / stale

    r = (await post(mail(dkim="fail", spf="softfail"))).json()
    assert r == {"outcome": "rejected", "reason": "sender not authenticated (no DKIM/SPF pass)"}
    assert (await post(mail(**{"from": "stranger@evil.test"}))).json()["reason"] == "unknown sender"
    assert (await post(mail(to="support+NOPE@vendor.test"))).json()["outcome"] == "rejected"

    m = mail(attachments=[{"filename": "log.txt", "content_b64": _b64.b64encode(b"error at line 4\n").decode()},
                          {"filename": "evil.exe", "content_b64": _b64.b64encode(b"MZ\x90\x00").decode()}])
    created = (await post(m)).json()
    assert created["outcome"] == "created" and created["key"].startswith("ACME-") and created["attachments"] == 1
    t = (await client.get(f"/api/v1/tickets/{created['key']}", headers=h("alice"))).json()
    assert t["title"] == "Printer queue stuck" and "since 9am" in t["description"] and "old text" not in t["description"]
    assert (await post({**m})).json() == {"outcome": "duplicate"}                    # same Message-ID

    reply = (await post(mail(subject=f"Re: [{created['key']}] Printer queue stuck", text="Now fixed, thanks!"))).json()
    assert reply["outcome"] == "replied" and reply["key"] == created["key"]
    convo = (await client.get(f"/api/v1/tickets/{created['key']}/comments", headers=h("alice"))).json()
    assert convo[-1]["content"] == "Now fixed, thanks!"

    # Another tenant's key in the subject is never treated as a reply target
    bob_t = (await client.post("/api/v1/tickets", headers=h("bob"), json={
        "project_id": str(world.project), "title": "Globex private"})).json()
    cross = (await post(mail(subject=f"Re: [{bob_t['key']}] hello", text="inject"))).json()
    assert cross["outcome"] == "created" and cross["key"] != bob_t["key"]
    bob_comments = (await client.get(f"/api/v1/tickets/{bob_t['key']}/comments", headers=h("bob"))).json()
    assert all(c["content"] != "inject" for c in bob_comments)
    log = await owner.fetch("SELECT outcome, count(*) AS n FROM inbound_mails GROUP BY 1")
    assert {r["outcome"] for r in log} >= {"created", "replied", "rejected"}


class _FakeMessages:
    def __init__(self):
        self.calls: list[dict] = []
        self.reply: dict = {}
        self.stop_reason = "end_turn"

    async def create(self, **kw):
        import json as _json
        from types import SimpleNamespace as NS
        self.calls.append(kw)
        return NS(stop_reason=self.stop_reason, model=kw["model"], _request_id="req_test",
                  usage=NS(input_tokens=1200, output_tokens=180),
                  content=[NS(type="text", text=_json.dumps(self.reply))])


class _FakeClient:
    def __init__(self):
        from types import SimpleNamespace as NS
        self.messages = _FakeMessages()
        self.beta = NS(messages=self.messages)


async def test_ai_assistance_is_opt_in_minimised_and_audited(client, h, world, owner):
    from app.core import settings_store
    from app.modules.servicedesk import ai
    fake = _FakeClient()
    ai.set_client(fake)
    try:
        t = (await client.post("/api/v1/tickets", headers=h("alice"), json={
            "project_id": str(world.project), "title": "Login fails after upgrade",
            "description": "Since 2.4 login fails. My password: Hunter2! and token sk-ant-abcdefghijklmnopqr"})).json()
        k = t["key"]
        await client.post(f"/api/v1/tickets/{k}/comments", headers=h("agent"),
                          json={"content": "INTERNAL ONLY: customer account flagged for churn", "audience": "internal"})
        await client.post(f"/api/v1/tickets/{k}/comments", headers=h("agent"),
                          json={"content": "Could you share the exact error?", "audience": "public"})
        # 1) platform switch off
        r = await client.post(f"/api/v1/tickets/{k}/ai/summary", headers=h("agent"))
        assert r.status_code == 503 and fake.messages.calls == []
        assert (await client.put("/api/v1/settings/ai", headers=h("admin"),
                                 json={"enabled": True, "model": "claude-opus-5-5", "effort": "medium"})).status_code == 200
        settings_store.invalidate()
        # 2) organisation has not consented
        r = await client.post(f"/api/v1/tickets/{k}/ai/summary", headers=h("agent"))
        assert r.status_code == 403 and fake.messages.calls == []
        assert (await client.get(f"/api/v1/tickets/{k}/ai/status", headers=h("agent"))).json()["available"] is False
        # the customer's own administrator gives consent
        consent = await client.patch(f"/api/v1/organizations/{world.org_a}/settings", headers=h("andy_mgr"),
                                     json={"ai_enabled": True})
        assert consent.status_code == 200 and consent.json()["ai_enabled"] is True
        # 3) customers never reach the AI endpoints
        assert (await client.post(f"/api/v1/tickets/{k}/ai/summary", headers=h("alice"))).status_code == 404

        fake.messages.reply = {"summary": "Login broken since 2.4.", "open_questions": ["Exact error?"], "next_steps": ["Ask for logs"]}
        s = (await client.post(f"/api/v1/tickets/{k}/ai/summary", headers=h("agent"))).json()
        assert s["result"]["summary"] == "Login broken since 2.4." and "review" in s["notice"]
        call = fake.messages.calls[-1]
        prompt = call["messages"][0]["content"]
        assert call["model"] == "claude-opus-5-5" and call["fallbacks"] == "default"
        assert call["output_config"]["format"]["type"] == "json_schema" and call["output_config"]["effort"] == "medium"
        assert call["system"][0]["cache_control"] == {"type": "ephemeral"}
        assert "Hunter2" not in prompt and "sk-ant-abcdefghijklmnopqr" not in prompt and "[REDACTED" in prompt
        assert "INTERNAL ONLY" in prompt                          # staff summary may use internal notes

        fake.messages.reply = {"draft": "Thanks — could you send the exact error message?", "needs_human_check": []}
        d = (await client.post(f"/api/v1/tickets/{k}/ai/reply-draft", headers=h("agent"))).json()
        assert d["result"]["draft"].startswith("Thanks")
        reply_prompt = fake.messages.calls[-1]["messages"][0]["content"]
        assert "INTERNAL ONLY" not in reply_prompt and "Could you share the exact error?" in reply_prompt

        fake.messages.reply = {"type": "defect", "severity": "high", "priority": "p2", "component": "Made-up module",
                               "rationale": "Regression after upgrade"}
        tr = (await client.post(f"/api/v1/tickets/{k}/ai/triage", headers=h("agent"))).json()
        assert tr["result"]["priority"] == "p2" and tr["result"]["component"] is None   # only real components

        fake.messages.stop_reason = "refusal"
        refused = (await client.post(f"/api/v1/tickets/{k}/ai/summary", headers=h("agent"))).json()
        assert refused["result"] is None and "declined" in refused["problem"]          # and its call stays audited
        rows = await owner.fetch("SELECT action, after_state FROM audit_logs WHERE action LIKE 'ai.%' AND entity_id = $1",
                                 __import__("uuid").UUID(t["id"]))
        assert {r["action"] for r in rows} == {"ai.summary", "ai.reply", "ai.triage"} and len(rows) == 4
        logged = " ".join(r["after_state"] for r in rows)
        assert "input_tokens" in logged and "Login broken" not in logged and "Hunter2" not in logged   # no content
    finally:
        ai.set_client(None)
        await client.put("/api/v1/settings/ai", headers=h("admin"), json={"enabled": False, "model": "claude-opus-5-5",
                                                                          "effort": "medium"})
        await client.patch(f"/api/v1/organizations/{world.org_a}/settings", headers=h("admin"), json={"ai_enabled": False})
        settings_store.invalidate()
