"""Phase 8.5: Slack / Microsoft Teams channels on the outbound webhook pipeline."""

from __future__ import annotations

import json
import uuid

import httpx
import pytest

pytestmark = pytest.mark.asyncio(loop_scope="session")

SLACK = "https://hooks.slack.com/services/T0001/B0001/abcdefSECRETtoken"
TEAMS = "https://prod-01.westeurope.logic.azure.com:443/workflows/abc/triggers/manual/paths/invoke?sig=SECRETsig"


async def _drain(owner):
    from app.core.db import SYSTEM_CONTEXT, unit_of_work
    from app.modules.notifications.dispatcher import process_outbox
    for _ in range(50):
        async with unit_of_work(SYSTEM_CONTEXT) as db:
            if await process_outbox(db, batch=200) == 0:
                break


async def _hook(client, h, **body):
    r = await client.post("/api/v1/webhooks", headers=h("admin"), json=body)
    assert r.status_code == 201, r.text
    return r.json()


async def test_chat_channel_rules(client, h, world, owner):
    for fmt, url in (("slack", "https://evil.example.com/services/x"), ("teams", "https://hooks.slack.com/x"),
                     ("teams", "https://logic.azure.com.evil.example/x")):
        r = await client.post("/api/v1/webhooks", headers=h("admin"), json={"url": url, "format": fmt,
                                                                           "events": ["ticket.created"]})
        assert r.status_code == 422, (fmt, url)
    s = await _hook(client, h, url=SLACK, format="slack", name="#support", events=["ticket.created"])
    assert "signing_secret" not in s and "SECRETtoken" not in s["url"] and s["url"].startswith("https://hooks.slack.com/")
    row = await owner.fetchrow("SELECT url, secret FROM webhook_subscriptions WHERE id = $1", uuid.UUID(s["id"]))
    from app.core.security import decrypt_secret
    assert decrypt_secret(row["secret"]) == SLACK and "SECRET" not in row["url"]
    listed = (await client.get("/api/v1/webhooks", headers=h("admin"))).json()
    assert any(x["id"] == s["id"] and x["format"] == "slack" and x["name"] == "#support" for x in listed)
    assert "SECRET" not in json.dumps(listed)
    plain = await _hook(client, h, url="https://hooks.example.com/cslms", events=["ticket.created"])
    assert (await client.post(f"/api/v1/webhooks/{plain['id']}/test", headers=h("admin"))).status_code == 422
    await client.delete(f"/api/v1/webhooks/{s['id']}", headers=h("admin"))
    await client.delete(f"/api/v1/webhooks/{plain['id']}", headers=h("admin"))


async def test_chat_messages_internal_vs_customer_and_delivery(client, h, world, owner, monkeypatch):
    from app.core.db import SYSTEM_CONTEXT, unit_of_work
    from app.modules.notifications import delivery
    other = uuid.uuid4()
    await owner.execute("INSERT INTO projects (id, organization_id, key, name) VALUES ($1, $2, 'CHATX', 'Chat filter test')",
                        other, world.internal_org)
    staff = await _hook(client, h, url=SLACK, format="slack", events=["ticket.transitioned", "note.created"],
                        project_id=str(world.project))
    cust = await _hook(client, h, url=TEAMS, format="teams", events=["ticket.transitioned", "comment.created"],
                       organization_id=str(world.org_a))
    elsewhere = await _hook(client, h, url=SLACK, format="slack", events=["ticket.transitioned"], project_id=str(other))

    t = (await client.post("/api/v1/tickets", headers=h("alice"), json={
        "project_id": str(world.project), "title": "Chat test: export is slow"})).json()
    r = await client.post(f"/api/v1/tickets/{t['key']}/transitions", headers=h("agent"), json={
        "to_status": "triaged", "severity": "high", "priority": "p2"})
    assert r.status_code == 200, r.text
    await client.post(f"/api/v1/tickets/{t['key']}/comments", headers=h("agent"),
                      json={"content": "internal only", "audience": "internal"})
    await _drain(owner)
    rows = await owner.fetch("""SELECT s.id::text AS sub, d.event_type, d.body FROM webhook_deliveries d
                                JOIN webhook_subscriptions s ON s.id = d.subscription_id
                                WHERE (d.body->'ticket'->>'key') = $1""", t["key"])
    by = {(r["sub"], r["event_type"]): json.loads(r["body"]) for r in rows}
    st = by[(staff["id"], "ticket.transitioned")]["chat"]
    assert st["title"] == f"[{t['key']}] Status new → triaged" and "/workspace/tickets/" in st["url"]
    assert (staff["id"], "note.created") in by
    cu = by[(cust["id"], "ticket.transitioned")]["chat"]
    assert cu["title"] == f"[{t['key']}] Now: Under Review" and "/portal/tickets/" in cu["url"]   # customer-safe
    assert (cust["id"], "comment.created") not in by                                            # internal note never
    assert not any(k[0] == elsewhere["id"] for k in by)                                          # project filter

    sent: list[tuple[str, dict]] = []

    def handler(req: httpx.Request) -> httpx.Response:
        sent.append((str(req.url), json.loads(req.content)))
        return httpx.Response(200, text="ok")

    monkeypatch.setattr(delivery, "check_target", lambda url: None)          # no DNS in tests
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as c:
        async with unit_of_work(SYSTEM_CONTEXT) as db:
            await delivery.deliver_webhooks(db, batch=200, client=c)
    slack = [b for u, b in sent if u == SLACK and t["key"] in b.get("text", "")]
    assert slack and slack[0]["text"].startswith(f"*[{t['key']}]") and "Open in CSLMS" in slack[0]["text"]
    teams = [b for u, b in sent if u.startswith("https://prod-01.westeurope.logic.azure.com")
             and t["key"] in json.dumps(b)]          # earlier tests may leave other events in the outbox
    card = teams[0]["attachments"][0]
    assert card["contentType"] == "application/vnd.microsoft.card.adaptive"
    assert card["content"]["body"][0]["text"] == f"[{t['key']}] Now: Under Review"
    assert card["content"]["actions"][0]["url"].endswith(f"/portal/tickets/{t['key']}")
    for x in (staff, cust, elsewhere):
        await client.delete(f"/api/v1/webhooks/{x['id']}", headers=h("admin"))
