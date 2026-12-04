"""Phase 8.3/8.4: GDPR export (and, below, erasure and retention)."""

from __future__ import annotations

import hashlib
import io
import json
import uuid
import zipfile

import pytest

pytestmark = pytest.mark.asyncio(loop_scope="session")


def _unzip(content: bytes) -> dict[str, bytes]:
    with zipfile.ZipFile(io.BytesIO(content)) as z:
        return {n: z.read(n) for n in z.namelist()}


async def test_self_export_is_complete_customer_safe_and_signed(client, h, world, owner):
    t = (await client.post("/api/v1/tickets", headers=h("alice"), json={
        "project_id": str(world.project), "title": "P8 export: my printer", "description": "It jams"})).json()
    await client.post(f"/api/v1/tickets/{t['key']}/comments", headers=h("alice"), json={"content": "Still jams"})
    await client.post(f"/api/v1/tickets/{t['key']}/comments", headers=h("agent"),
                      json={"content": "INTERNAL: customer misuses tray", "audience": "internal"})
    r = await client.get("/api/v1/auth/me/data-export", headers=h("alice"))
    assert r.status_code == 200 and r.headers["content-type"] == "application/zip"
    assert "attachment" in r.headers["content-disposition"] and r.headers["cache-control"] == "no-store"
    files = _unzip(r.content)
    assert {"README.txt", "manifest.json", "profile.json", "requests.json", "comments.json", "audit_entries.json"} <= set(files)
    profile = json.loads(files["profile.json"])
    assert profile["email"] == "alice@test.local" and "password_hash" not in profile and "mfa_secret" not in profile
    reqs = json.loads(files["requests.json"])
    mine = next(x for x in reqs if x["key"] == t["key"])
    assert mine["stage"] == "Submitted" and "status" not in mine          # customer-safe projection
    everything = b"".join(files.values())
    assert b"INTERNAL: customer misuses tray" not in everything            # never internal staff notes
    assert b"Still jams" in files["comments.json"]
    manifest = json.loads(files["manifest.json"])
    for name, digest in manifest["files"].items():
        assert hashlib.sha256(files[name]).hexdigest() == digest
    assert manifest["subject"]["email"] == "alice@test.local"
    assert (await client.post("/api/v1/data-exports/verify", headers=h("alice"), json=manifest)).json() == {"valid": True}
    tampered = {**manifest, "counts": {**manifest["counts"], "requests": 0}}
    assert (await client.post("/api/v1/data-exports/verify", headers=h("alice"), json=tampered)).json() == {"valid": False}
    n = await owner.fetchval("SELECT count(*) FROM audit_logs WHERE action = 'gdpr.export' AND entity_id = $1",
                             world.users["alice"])
    assert n >= 1


async def test_export_on_behalf_follows_admin_scope(client, h, world):
    # Customer admins: their own organisation's people only
    ok = await client.get(f"/api/v1/users/{world.users['alice']}/data-export", headers=h("andy_mgr"))
    assert ok.status_code == 200 and "alice" in ok.headers["content-disposition"]
    assert (await client.get(f"/api/v1/users/{world.users['bob']}/data-export", headers=h("andy_mgr"))).status_code == 404
    assert (await client.get(f"/api/v1/users/{world.users['alice']}/data-export", headers=h("dev"))).status_code == 404
    assert (await client.get(f"/api/v1/users/{world.users['alice']}/data-export", headers=h("bob"))).status_code == 404
    # Platform administrators: anyone, incl. staff (whose export includes their time entries)
    staff = await client.get(f"/api/v1/users/{world.users['dev']}/data-export", headers=h("admin"))
    assert staff.status_code == 200
    assert "time_entries.json" in _unzip(staff.content)
    assert (await client.get(f"/api/v1/users/{uuid.uuid4()}/data-export", headers=h("admin"))).status_code == 404


async def _person(client, h, world, email: str) -> uuid.UUID:
    from tests.conftest import PASSWORD
    r = await client.post("/api/v1/users", headers=h("admin"), json={
        "email": email, "display_name": "Erin Erasable", "organization_id": str(world.org_a), "role": "customer_user",
        "password": PASSWORD})
    assert r.status_code == 201, r.text
    return uuid.UUID(r.json()["id"])


async def test_erasure_anonymises_but_keeps_records_and_audit_chain(client, h, world, owner):
    from app.core.audit import seal
    from app.core.db import SYSTEM_CONTEXT, unit_of_work
    from tests.conftest import PASSWORD
    uid = await _person(client, h, world, "erin.erasable@acme.example.com")
    tok = (await client.post("/api/v1/auth/login", json={"email": "erin.erasable@acme.example.com", "password": PASSWORD})).json()
    hd = {"Authorization": f"Bearer {tok['access_token']}"}
    t = (await client.post("/api/v1/tickets", headers=hd, json={"project_id": str(world.project),
                                                                "title": "Erasure test request"})).json()
    await client.post(f"/api/v1/tickets/{t['key']}/comments", headers=hd, json={"content": "My phone is +44 7700 900123"})
    body = {"confirm_email": "erin.erasable@acme.example.com", "reason": "GDPR Art. 17 request #123"}
    async with unit_of_work(SYSTEM_CONTEXT) as db:
        while await seal(db) > 0:
            pass
    # Baseline (another test deliberately tampers with entry #2 to prove detection; that break may already exist)
    before = (await client.get("/api/v1/audit-logs/verify", headers=h("auditor"))).json()
    assert (await client.post(f"/api/v1/users/{uid}/erase", headers=h("andy_mgr"), json=body)).status_code == 403
    assert (await client.post(f"/api/v1/users/{uid}/erase", headers=h("admin"),
                              json={**body, "confirm_email": "someone@else.test"})).status_code == 422
    assert (await client.post(f"/api/v1/users/{world.users['admin']}/erase", headers=h("admin"),
                              json={**body, "confirm_email": "admin@test.local"})).status_code == 403
    r = await client.post(f"/api/v1/users/{uid}/erase", headers=h("admin"), json=body)
    assert r.status_code == 200, r.text
    assert r.json()["removed"]["comments_redacted"] == 1 and r.json()["removed"]["sessions"] >= 1
    u = await owner.fetchrow("SELECT email, display_name, password_hash, status::text, erased_at FROM users WHERE id = $1", uid)
    assert u["email"].endswith("@erased.invalid") and u["display_name"].startswith("Former user ")
    assert u["password_hash"] is None and u["status"] == "deactivated" and u["erased_at"] is not None
    assert await owner.fetchval("SELECT content FROM ticket_comments WHERE author_id = $1", uid) == \
        "[Removed at the request of the author]"
    assert await owner.fetchval("SELECT reporter_id FROM tickets WHERE key = $1", t["key"]) == uid   # record kept
    assert (await client.post("/api/v1/auth/refresh", json={"refresh_token": tok["refresh_token"]})).status_code == 401
    assert (await client.post("/api/v1/auth/login", json={"email": "erin.erasable@acme.example.com",
                                                          "password": PASSWORD})).status_code == 401
    assert (await client.post(f"/api/v1/users/{uid}/erase", headers=h("admin"), json={
        **body, "confirm_email": u["email"]})).status_code == 409
    # The audit trail is untouched and still verifies end to end
    async with unit_of_work(SYSTEM_CONTEXT) as db:
        while await seal(db) > 0:
            pass
    v = (await client.get("/api/v1/audit-logs/verify", headers=h("auditor"))).json()
    assert (v["intact"], v["first_broken_seq"]) == (before["intact"], before["first_broken_seq"])   # no new break
    assert await owner.fetchval("SELECT count(*) FROM audit_logs WHERE action = 'gdpr.erasure' AND entity_id = $1", uid) == 1


async def test_legal_hold_blocks_erasure(client, h, world, owner):
    uid = await _person(client, h, world, "held.person@acme.example.com")
    body = {"confirm_email": "held.person@acme.example.com", "reason": "GDPR request"}
    assert (await client.put(f"/api/v1/users/{uid}/legal-hold", headers=h("admin"),
                             json={"reason": "Litigation 2026-17"})).status_code == 200
    blocked = await client.post(f"/api/v1/users/{uid}/erase", headers=h("admin"), json=body)
    assert blocked.status_code == 409 and "Litigation 2026-17" in blocked.text
    await client.put(f"/api/v1/users/{uid}/legal-hold", headers=h("admin"), json={"reason": None})
    await client.put(f"/api/v1/organizations/{world.org_a}/legal-hold", headers=h("admin"), json={"reason": "Regulator inquiry"})
    assert (await client.post(f"/api/v1/users/{uid}/erase", headers=h("admin"), json=body)).status_code == 409
    state = (await client.get(f"/api/v1/users/{uid}/privacy", headers=h("admin"))).json()
    assert state["org_hold"] == "Regulator inquiry" and state["erased_at"] is None
    await client.put(f"/api/v1/organizations/{world.org_a}/legal-hold", headers=h("admin"), json={"reason": None})
    assert (await client.post(f"/api/v1/users/{uid}/erase", headers=h("admin"), json=body)).status_code == 200
    assert (await client.put(f"/api/v1/users/{uid}/legal-hold", headers=h("andy_mgr"),
                             json={"reason": "nope nope"})).status_code == 403


async def test_retention_run(client, h, world, owner):
    from app.core import settings_store
    from app.core.db import SYSTEM_CONTEXT, unit_of_work
    from app.modules.admin.privacy import apply_retention
    bad = await client.put("/api/v1/settings/retention", headers=h("admin"), json={
        "session_days": 1, "notification_days": 365, "token_days": 30, "deactivated_user_days": 0})
    assert bad.status_code == 422
    ok = await client.put("/api/v1/settings/retention", headers=h("admin"), json={
        "session_days": 90, "notification_days": 365, "token_days": 30, "deactivated_user_days": 30})
    assert ok.status_code == 200
    settings_store.invalidate()
    gone = await _person(client, h, world, "ret.gone@acme.example.com")
    kept = await _person(client, h, world, "ret.kept@acme.example.com")
    held_u = await _person(client, h, world, "ret.held@acme.example.com")
    await owner.execute("UPDATE users SET legal_hold_reason = 'Audit 2026' WHERE id = $1", held_u)
    for u in (gone, held_u):
        await owner.execute("""INSERT INTO refresh_tokens (user_id, family_id, token_hash, expires_at, revoked_at, created_at)
                               VALUES ($1, gen_random_uuid(), md5(random()::text) || md5(random()::text),
                                       now() - interval '200 days', now() - interval '200 days',
                                       now() - interval '200 days')""", u)
    # 'gone' and 'held' were deactivated 60 days ago; 'kept' only yesterday
    await owner.execute("ALTER TABLE users DISABLE TRIGGER users_touch")
    try:
        await owner.execute("UPDATE users SET status = 'deactivated', updated_at = now() - interval '60 days' "
                            "WHERE id = ANY($1::uuid[])", [gone, held_u])
        await owner.execute("UPDATE users SET status = 'deactivated', updated_at = now() - interval '1 day' WHERE id = $1",
                            kept)
    finally:
        await owner.execute("ALTER TABLE users ENABLE TRIGGER users_touch")
    async with unit_of_work(SYSTEM_CONTEXT) as db:
        n = await apply_retention(db)
    assert n >= 2
    assert await owner.fetchval("SELECT erased_at IS NOT NULL FROM users WHERE id = $1", gone) is True
    assert await owner.fetchval("SELECT erased_at IS NULL FROM users WHERE id = $1", kept) is True
    assert await owner.fetchval("SELECT erased_at IS NULL FROM users WHERE id = $1", held_u) is True
    assert await owner.fetchval("SELECT count(*) FROM refresh_tokens WHERE user_id = $1", held_u) == 1   # legal hold
    assert await owner.fetchval("SELECT count(*) FROM audit_logs WHERE action = 'retention.run'") >= 1
    await client.put("/api/v1/settings/retention", headers=h("admin"), json={
        "session_days": 90, "notification_days": 365, "token_days": 30, "deactivated_user_days": 0})
    settings_store.invalidate()
