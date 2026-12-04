"""Phase 6: engineering basics (internal items, hierarchy, watching, mentions, labels, backlog, bulk, time)."""

from __future__ import annotations

import datetime as dt
import uuid

import pytest

pytestmark = pytest.mark.asyncio(loop_scope="session")


async def _story(client, h, world, title, *, who="lead", type_="story", **extra):
    r = await client.post("/api/v1/tickets", headers=h(who), json={
        "project_id": str(world.project), "title": title, "type": type_, **extra})
    assert r.status_code == 201, r.text
    return r.json()


async def _drain(owner):
    from app.core.db import SYSTEM_CONTEXT, unit_of_work
    from app.modules.notifications.dispatcher import process_outbox
    for _ in range(50):
        async with unit_of_work(SYSTEM_CONTEXT) as db:
            if await process_outbox(db, batch=200) == 0:
                break


async def test_internal_items_start_ready_and_customer_items_start_new(client, h, world):
    s = await _story(client, h, world, "P6 ready story", labels=["Backend", "api v2"],
                     assignee_id=str(world.users["dev"]))
    assert s["status"] == "triaged"                              # F-19
    assert s["labels"] == ["backend", "api-v2"] and s["assignee_id"] == str(world.users["dev"])
    req = (await client.post("/api/v1/tickets", headers=h("alice"), json={
        "project_id": str(world.project), "title": "P6 customer request"})).json()
    assert req["stage"] == "Submitted" and "labels" not in req   # customers never see labels
    bad = await client.post("/api/v1/tickets", headers=h("lead"), json={
        "project_id": str(world.project), "title": "x", "type": "story", "labels": ["no spaces!"]})
    assert bad.status_code == 422
    # Only people allowed to assign may assign at creation
    r = await client.post("/api/v1/tickets", headers=h("dev"), json={
        "project_id": str(world.project), "title": "self-assign", "type": "task", "assignee_id": str(world.users["dev"])})
    assert r.status_code == 403


async def test_children_listing_is_staff_only(client, h, world):
    epic = await _story(client, h, world, "P6 epic", type_="epic")
    a = await _story(client, h, world, "P6 child a", parent_id=epic["id"])
    b = await _story(client, h, world, "P6 child b", parent_id=epic["id"])
    kids = (await client.get(f"/api/v1/tickets/{epic['key']}/children", headers=h("dev"))).json()
    assert [k["key"] for k in kids] == [a["key"], b["key"]]
    assert (await client.get(f"/api/v1/tickets/{epic['key']}/children", headers=h("alice"))).status_code == 404


async def test_watch_mentions_and_notifications(client, h, world, owner):
    s = await _story(client, h, world, "P6 watched story")
    assert (await client.put(f"/api/v1/tickets/{s['key']}/watch", headers=h("dev"))).status_code == 204
    w = (await client.get(f"/api/v1/tickets/{s['key']}/watchers", headers=h("dev"))).json()
    assert w["watching"] is True and [x["display_name"] for x in w["watchers"]] == ["Dev"]

    # Mentioning a customer user is refused; mentioning staff makes them a watcher and notifies them.
    bad = await client.post(f"/api/v1/tickets/{s['key']}/comments", headers=h("lead"), json={
        "content": "hi @alice", "audience": "internal", "mentions": [str(world.users["alice"])]})
    assert bad.status_code == 422
    ok = await client.post(f"/api/v1/tickets/{s['key']}/comments", headers=h("lead"), json={
        "content": "@Dev2 can you look at this?", "audience": "internal", "mentions": [str(world.users["dev2"])]})
    assert ok.status_code == 201, ok.text
    w = (await client.get(f"/api/v1/tickets/{s['key']}/watchers", headers=h("dev2"))).json()
    assert w["watching"] is True
    await _drain(owner)
    subj = {r["user_id"]: r["subject"] for r in await owner.fetch(
        "SELECT user_id, subject FROM notifications WHERE subject LIKE $1", f"[{s['key']}]%")}
    assert "mentioned you" in subj[world.users["dev2"]]
    assert "internal note" in subj[world.users["dev"]]          # staff watcher notified
    assert world.users["lead"] not in subj                       # author is never notified

    assert (await client.delete(f"/api/v1/tickets/{s['key']}/watch", headers=h("dev"))).status_code == 204
    assert (await client.get(f"/api/v1/tickets/{s['key']}/watchers", headers=h("dev"))).json()["watching"] is False
    assert (await client.put(f"/api/v1/tickets/{s['key']}/watch", headers=h("alice"))).status_code == 404

    d = (await client.get("/api/v1/staff-directory?q=dev", headers=h("qa"))).json()
    assert {x["display_name"] for x in d} >= {"Dev", "Dev2"}
    assert (await client.get("/api/v1/staff-directory", headers=h("alice"))).status_code == 404


async def test_labels_search_and_bulk_respect_guards(client, h, world, owner):
    keys = [(await _story(client, h, world, f"P6 bulk {i}"))["key"] for i in range(3)]
    r = (await client.post("/api/v1/tickets/bulk", headers=h("lead"), json={
        "keys": keys, "set": {"labels_add": ["Bulk-Test"], "priority": "p2"}})).json()
    assert r["succeeded"] == 3
    found = (await client.post("/api/v1/tickets/search", headers=h("dev"), json={"labels": ["bulk-test"]})).json()
    assert sorted(t["key"] for t in found["items"]) == sorted(keys)
    labels = (await client.get(f"/api/v1/projects/{world.project}/labels", headers=h("dev"))).json()
    assert any(lab["label"] == "bulk-test" and lab["uses"] >= 3 for lab in labels)

    # Workflow guards still apply per item: Triaged -> Assigned needs an assignee.
    r = (await client.post("/api/v1/tickets/bulk", headers=h("lead"), json={
        "keys": keys, "transition": {"to_status": "assigned"}})).json()
    assert r["succeeded"] == 0 and "assignee" in r["results"][0]["error"].lower()
    await client.post("/api/v1/tickets/bulk", headers=h("lead"), json={
        "keys": keys[:2], "set": {"assignee_id": str(world.users["dev"])}})
    r = (await client.post("/api/v1/tickets/bulk", headers=h("lead"), json={
        "keys": keys, "transition": {"to_status": "assigned"}})).json()
    assert r["succeeded"] == 2 and [x["ok"] for x in r["results"]] == [True, True, False]
    # A support agent scoped to Globex cannot touch internal items: each fails as not found.
    r = (await client.post("/api/v1/tickets/bulk", headers=h("scoped_agent"), json={
        "keys": keys, "set": {"priority": "p1"}})).json()
    assert r["succeeded"] == 0
    assert (await client.post("/api/v1/tickets/bulk", headers=h("alice"), json={
        "keys": keys, "set": {"priority": "p1"}})).status_code == 404
    n = await owner.fetchval("SELECT count(*) FROM audit_logs WHERE action = 'ticket.update' AND entity_id = ANY($1)",
                             [uuid.UUID((await client.get(f"/api/v1/tickets/{k}", headers=h("dev"))).json()["id"])
                              for k in keys])
    assert n == 5          # 3 label+priority updates + 2 assignments, each item audited on its own


async def test_backlog_ranking(client, h, world, owner):
    # Isolated project so other tests' items don't interfere
    pid = uuid.uuid4()
    await owner.execute("INSERT INTO projects (id, organization_id, key, name) VALUES ($1, $2, 'BKLG', 'Backlog test')",
                        pid, world.internal_org)
    mk = [(await client.post("/api/v1/tickets", headers=h("lead"), json={
        "project_id": str(pid), "title": f"B{i}", "type": "story"})).json() for i in range(3)]
    a, b, c = (m["key"] for m in mk)
    order = [t["key"] for t in (await client.get(f"/api/v1/projects/{pid}/backlog", headers=h("dev"))).json()]
    assert order == [a, b, c]
    r = await client.post(f"/api/v1/tickets/{c}/rank", headers=h("lead"), json={"below": a})
    assert r.status_code == 200, r.text
    r = await client.post(f"/api/v1/tickets/{a}/rank", headers=h("lead"), json={"above": b})
    order = [t["key"] for t in (await client.get(f"/api/v1/projects/{pid}/backlog", headers=h("dev"))).json()]
    assert order == [c, b, a]
    assert (await client.post(f"/api/v1/tickets/{a}/rank", headers=h("lead"),
                              json={"above": "NOPE-1"})).status_code == 422
    assert (await client.get(f"/api/v1/projects/{pid}/backlog", headers=h("alice"))).status_code == 404


async def test_time_logging(client, h, world, owner, app_conn):
    s = await _story(client, h, world, "P6 timed story")
    today = dt.date.today()
    r = await client.post(f"/api/v1/tickets/{s['key']}/worklogs", headers=h("dev"),
                          json={"work_date": today.isoformat(), "minutes": 90, "note": "investigation"})
    assert r.status_code == 201, r.text
    wid = r.json()["id"]
    assert (await client.post(f"/api/v1/tickets/{s['key']}/worklogs", headers=h("dev"), json={
        "work_date": (today + dt.timedelta(days=1)).isoformat(), "minutes": 10})).status_code == 422
    assert (await client.post(f"/api/v1/tickets/{s['key']}/worklogs", headers=h("dev"), json={
        "work_date": today.isoformat(), "minutes": 1400})).status_code == 422      # > 24h in one day
    logs = (await client.get(f"/api/v1/tickets/{s['key']}/worklogs", headers=h("qa"))).json()
    assert logs["total_minutes"] == 90 and logs["entries"][0]["user_name"] == "Dev"

    q = f"from={today.isoformat()}&to={today.isoformat()}"
    assert (await client.get(f"/api/v1/reports/time?{q}", headers=h("dev"))).status_code == 403   # others' hours
    mine = (await client.get(f"/api/v1/reports/time?{q}&mine=true", headers=h("dev"))).json()
    assert mine["total_hours"] >= 1.5
    team = (await client.get(f"/api/v1/reports/time?{q}&group_by=ticket", headers=h("lead"))).json()
    assert any(s["key"] in row["name"] for row in team["rows"])
    csv_r = await client.get(f"/api/v1/reports/time?{q}&format=csv", headers=h("auditor"))
    assert csv_r.status_code == 200 and csv_r.text.startswith("user,hours,entries")

    # Customers never see time entries: API and database both refuse.
    assert (await client.get(f"/api/v1/tickets/{s['key']}/worklogs", headers=h("alice"))).status_code == 404
    async with app_conn.transaction():
        await app_conn.execute("SELECT set_config('app.principal_kind', 'customer', true), "
                               "set_config('app.tenant_id', $1, true)", str(world.org_a))
        assert await app_conn.fetchval("SELECT count(*) FROM work_logs") == 0

    assert (await client.delete(f"/api/v1/worklogs/{wid}", headers=h("dev2"))).status_code == 403
    assert (await client.delete(f"/api/v1/worklogs/{wid}", headers=h("dev"))).status_code == 204
    assert await owner.fetchval("SELECT count(*) FROM audit_logs WHERE entity_id = $1", uuid.UUID(wid)) == 2
