"""Phase 8.2: SCIM 2.0 provisioning, replaying the requests Entra ID / Okta send."""

from __future__ import annotations

import uuid

import pytest

from tests.conftest import PASSWORD

pytestmark = pytest.mark.asyncio(loop_scope="session")


async def _org(owner, world, code: str, settings: str = "{}") -> uuid.UUID:
    oid = uuid.uuid4()
    await owner.execute("INSERT INTO organizations (id, name, short_code, kind, settings) "
                        "VALUES ($1, $2, $3, 'customer', $4::jsonb)", oid, f"{code} Ltd", code, settings)
    await owner.execute("INSERT INTO project_customers (project_id, organization_id) VALUES ($1, $2)", world.project, oid)
    return oid


async def _token(client, h, oid, who="admin") -> str:
    r = await client.post(f"/api/v1/organizations/{oid}/scim-tokens", headers=h(who), json={"name": "Entra provisioning"})
    assert r.status_code == 201, r.text
    assert r.json()["base_url"].endswith("/scim/v2")
    return r.json()["token"]


def S(tok: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {tok}", "Content-Type": "application/scim+json"}


ENTRA_USER = {
    "schemas": ["urn:ietf:params:scim:schemas:core:2.0:User"], "externalId": "aad-0001",
    "userName": "pat.provisioned@scima.example", "active": True, "displayName": "Pat Provisioned",
    "emails": [{"primary": True, "type": "work", "value": "pat.provisioned@scima.example"}],
    "name": {"formatted": "Pat Provisioned", "familyName": "Provisioned", "givenName": "Pat"},
}


async def test_scim_user_lifecycle_like_entra(client, h, world, owner):
    oid = await _org(owner, world, "SCIMA")
    tok = await _token(client, h, oid)
    assert (await client.get("/scim/v2/Users", headers=S("cslms_scim_nope"))).status_code == 401
    err = await client.get("/scim/v2/Users")
    assert err.status_code == 401 and err.json()["schemas"] == ["urn:ietf:params:scim:api:messages:2.0:Error"]
    assert (await client.get("/scim/v2/ServiceProviderConfig", headers=S(tok))).json()["patch"]["supported"] is True

    # Entra first checks whether the user exists
    q = await client.get('/scim/v2/Users?filter=userName eq "pat.provisioned@scima.example"', headers=S(tok))
    assert q.status_code == 200 and q.json()["totalResults"] == 0
    r = await client.post("/scim/v2/Users", headers=S(tok), json=ENTRA_USER)
    assert r.status_code == 201, r.text
    assert r.headers["content-type"].startswith("application/scim+json")
    u = r.json()
    assert u["active"] is True and u["externalId"] == "aad-0001" and u["groups"][0]["value"] == "customer_user"
    uid = uuid.UUID(u["id"])
    row = await owner.fetchrow("SELECT status::text, organization_id FROM users WHERE id = $1", uid)
    assert row["status"] == "invited" and row["organization_id"] == oid          # no SSO yet: invitation sent
    assert await owner.fetchval("SELECT count(*) FROM user_tokens WHERE user_id = $1 AND purpose = 'invite'", uid) == 1
    dup = await client.post("/scim/v2/Users", headers=S(tok), json=ENTRA_USER)
    assert dup.status_code == 409 and dup.json()["scimType"] == "uniqueness"
    assert (await client.get('/scim/v2/Users?filter=externalId eq "aad-0001"', headers=S(tok))).json()["totalResults"] == 1

    # Updates (Entra PATCH style, incl. path-less value objects)
    p = await client.patch(f"/scim/v2/Users/{uid}", headers=S(tok), json={
        "schemas": ["urn:ietf:params:scim:api:messages:2.0:PatchOp"],
        "Operations": [{"op": "Replace", "path": "displayName", "value": "Pat P. Provisioned"},
                       {"op": "Add", "value": {"externalId": "aad-0001b"}}]})
    assert p.status_code == 200 and p.json()["displayName"] == "Pat P. Provisioned" and p.json()["externalId"] == "aad-0001b"

    # Make the account usable, sign in, then the directory disables it: sessions end at once.
    from app.core.security import hash_password
    await owner.execute("UPDATE users SET status = 'active', password_hash = $2 WHERE id = $1", uid, hash_password(PASSWORD))
    login = (await client.post("/api/v1/auth/login", json={"email": "pat.provisioned@scima.example", "password": PASSWORD})).json()
    bearer = {"Authorization": f"Bearer {login['access_token']}"}
    assert (await client.get("/api/v1/auth/me", headers=bearer)).status_code == 200
    off = await client.patch(f"/scim/v2/Users/{uid}", headers=S(tok), json={
        "schemas": ["urn:ietf:params:scim:api:messages:2.0:PatchOp"],
        "Operations": [{"op": "Replace", "path": "active", "value": "False"}]})            # Entra sends a string
    assert off.status_code == 200 and off.json()["active"] is False
    assert (await client.get("/api/v1/auth/me", headers=bearer)).status_code == 401      # next request refused
    assert (await client.post("/api/v1/auth/refresh", json={"refresh_token": login["refresh_token"]})).status_code == 401
    on = await client.put(f"/scim/v2/Users/{uid}", headers=S(tok), json={**ENTRA_USER, "active": True})
    assert on.json()["active"] is True

    # DELETE deactivates, never deletes
    assert (await client.delete(f"/scim/v2/Users/{uid}", headers=S(tok))).status_code == 204
    assert await owner.fetchval("SELECT status::text FROM users WHERE id = $1", uid) == "deactivated"
    actions = {r["action"] for r in await owner.fetch("SELECT action FROM audit_logs WHERE entity_id = $1", uid)}
    assert {"user.create", "user.update", "user.status"} <= actions


async def test_scim_groups_map_to_roles(client, h, world, owner):
    oid = await _org(owner, world, "SCIMB")
    tok = await _token(client, h, oid)
    u = (await client.post("/scim/v2/Users", headers=S(tok), json={
        **ENTRA_USER, "userName": "gus@scimb.example", "emails": [], "externalId": "g1"})).json()
    groups = (await client.get("/scim/v2/Groups?excludedAttributes=members", headers=S(tok))).json()
    assert {g["id"] for g in groups["Resources"]} == {"customer_user", "customer_manager"}
    q = await client.get('/scim/v2/Groups?filter=displayName eq "CSLMS Customer Manager"', headers=S(tok))
    assert [g["id"] for g in q.json()["Resources"]] == ["customer_manager"]
    add = await client.patch("/scim/v2/Groups/customer_manager", headers=S(tok), json={
        "Operations": [{"op": "Add", "path": "members", "value": [{"value": u["id"]}]}]})
    assert add.status_code == 204
    g = (await client.get("/scim/v2/Groups/customer_manager", headers=S(tok))).json()
    assert [m["value"] for m in g["members"]] == [u["id"]]
    assert {x["value"] for x in (await client.get(f"/scim/v2/Users/{u['id']}", headers=S(tok))).json()["groups"]} == \
        {"customer_user", "customer_manager"}
    rm = await client.patch("/scim/v2/Groups/customer_manager", headers=S(tok), json={
        "Operations": [{"op": "Remove", "path": f'members[value eq "{u["id"]}"]'}]})
    assert rm.status_code == 204
    assert (await client.get("/scim/v2/Groups/customer_manager", headers=S(tok))).json()["members"] == []
    # Staff directory tokens can never grant System Administrator
    staff_tok = await _token(client, h, world.internal_org)
    sg = {g["id"] for g in (await client.get("/scim/v2/Groups", headers=S(staff_tok))).json()["Resources"]}
    assert "system_admin" not in sg and "support_agent" in sg
    assert (await client.get("/scim/v2/Groups/system_admin", headers=S(staff_tok))).status_code == 404
    bad = await client.post("/scim/v2/Groups", headers=S(staff_tok), json={"displayName": "Domain Admins"})
    assert bad.status_code == 400


async def test_scim_isolation_and_token_admin(client, h, world, owner):
    a = await _org(owner, world, "SCIMC", '{"allowed_email_domains": ["scimc.example"]}')
    b = await _org(owner, world, "SCIMD")
    ta, tb = await _token(client, h, a), await _token(client, h, b)
    ub = (await client.post("/scim/v2/Users", headers=S(tb), json={
        **ENTRA_USER, "userName": "only.b@scimd.example", "emails": [], "externalId": "b1"})).json()
    # Organisation A's token cannot see, change or filter for B's people
    assert (await client.get(f"/scim/v2/Users/{ub['id']}", headers=S(ta))).status_code == 404
    assert (await client.patch(f"/scim/v2/Users/{ub['id']}", headers=S(ta), json={
        "Operations": [{"op": "Replace", "path": "active", "value": False}]})).status_code == 404
    assert (await client.get('/scim/v2/Users?filter=userName eq "only.b@scimd.example"', headers=S(ta))).json()["totalResults"] == 0
    assert (await client.patch("/scim/v2/Groups/customer_manager", headers=S(ta), json={
        "Operations": [{"op": "Add", "path": "members", "value": [{"value": ub["id"]}]}]})).status_code == 404
    assert await owner.fetchval("SELECT status::text FROM users WHERE id = $1", uuid.UUID(ub["id"])) == "invited"
    # Allowed e-mail domains apply to provisioning too
    dom = await client.post("/scim/v2/Users", headers=S(ta), json={**ENTRA_USER, "userName": "x@gmail.com", "emails": []})
    assert dom.status_code == 400
    assert (await client.get('/scim/v2/Users?filter=title eq "x"', headers=S(ta))).json()["scimType"] == "invalidFilter"

    # Token administration: customer admins manage their own org only; tokens are listed without secrets
    own = await client.post(f"/api/v1/organizations/{world.org_a}/scim-tokens", headers=h("andy_mgr"), json={"name": "Acme IT"})
    assert own.status_code == 201
    assert (await client.post(f"/api/v1/organizations/{world.org_b}/scim-tokens", headers=h("andy_mgr"),
                              json={"name": "Other IT"})).status_code == 404
    assert (await client.post(f"/api/v1/organizations/{a}/scim-tokens", headers=h("agent"), json={"name": "Other IT"})).status_code == 403
    listed = (await client.get(f"/api/v1/organizations/{world.org_a}/scim-tokens", headers=h("andy_mgr"))).json()
    assert listed["tokens"][0]["prefix"].startswith("scim_") and "token" not in listed["tokens"][0]
    tid = listed["tokens"][0]["id"]
    assert (await client.delete(f"/api/v1/organizations/{world.org_a}/scim-tokens/{tid}", headers=h("andy_mgr"))).status_code == 204
    assert (await client.get("/scim/v2/Users", headers=S(own.json()["token"]))).status_code == 401
