"""Phase 7 — configurability: custom fields and project workflow rules (stricter-only overlay)."""

from __future__ import annotations

import uuid

import pytest

pytestmark = pytest.mark.asyncio(loop_scope="session")


async def _field(client, h, world, **kw):
    r = await client.post(f"/api/v1/projects/{world.project}/fields", headers=h("admin"), json=kw)
    assert r.status_code == 201, r.text
    return r.json()


async def _archive(client, h, *fields):
    for f in fields:
        await client.patch(f"/api/v1/fields/{f['id']}", headers=h("admin"), json={"is_active": False})


async def test_custom_fields_typed_scoped_and_hidden_from_customers(client, h, world, owner):
    base = {"project_id": str(world.project), "title": "Custom fields request", "description": "x"}
    # Only project administrators define fields; shapes are validated.
    assert (await client.post(f"/api/v1/projects/{world.project}/fields", headers=h("agent"),
                              json={"key": "nope", "label": "Nope", "field_type": "text"})).status_code == 403
    bad = [{"key": "s1", "label": "S", "field_type": "select"},
           {"key": "s2", "label": "S", "field_type": "text", "customer_editable": True},
           {"key": "s3", "label": "S", "field_type": "user", "audience": "customer"},
           {"key": "Bad Key", "label": "S", "field_type": "text"}]
    for b in bad:
        assert (await client.post(f"/api/v1/projects/{world.project}/fields", headers=h("admin"),
                                  json=b)).status_code == 422, b
    po = await _field(client, h, world, key="po_number", label="PO number", field_type="text", audience="customer",
                      customer_editable=True, required_on_create=True, applies_to=["request", "defect"])
    env = await _field(client, h, world, key="site", label="Site", field_type="select", options=["Prod", "Staging"],
                       audience="customer", customer_editable=True)
    notes = await _field(client, h, world, key="risk_notes", label="Risk notes", field_type="long_text")
    regions = await _field(client, h, world, key="regions", label="Regions", field_type="multi_select",
                           options=["EU", "US", "APAC"])
    owner_f = await _field(client, h, world, key="tech_owner", label="Technical owner", field_type="user")
    try:
        assert (await client.post(f"/api/v1/projects/{world.project}/fields", headers=h("admin"),
                                  json={"key": "po_number", "label": "Dup", "field_type": "text"})).status_code == 409
        # Customers see only active customer-visible definitions (RLS + filter).
        seen = {f["key"] for f in (await client.get(f"/api/v1/projects/{world.project}/fields",
                                                    headers=h("alice"))).json()}
        assert seen == {"po_number", "site"}
        # Required on create, customers may set only customer-editable fields.
        r = await client.post("/api/v1/tickets", headers=h("alice"), json=base)
        assert r.status_code == 422 and "PO number" in r.text
        r = await client.post("/api/v1/tickets", headers=h("alice"),
                              json={**base, "custom_fields": {"po_number": "PO-1", "risk_notes": "sneaky"}})
        assert r.status_code == 422 and "risk_notes" in r.text     # internal fields do not exist for customers
        r = await client.post("/api/v1/tickets", headers=h("alice"),
                              json={**base, "custom_fields": {"po_number": "PO-77", "site": "Mars"}})
        assert r.status_code == 422 and "Site" in r.text
        t = (await client.post("/api/v1/tickets", headers=h("alice"),
                               json={**base, "custom_fields": {"po_number": " PO-77 ", "site": "Prod"}})).json()
        k = t["key"]
        # Staff fill internal fields; values are validated by type.
        assert (await client.put(f"/api/v1/tickets/{k}/fields", headers=h("agent"),
                                 json={"values": {"regions": ["EU", "Moon"]}})).status_code == 422
        assert (await client.put(f"/api/v1/tickets/{k}/fields", headers=h("agent"),
                                 json={"values": {"tech_owner": str(world.users["alice"])}})).status_code == 422
        r = await client.put(f"/api/v1/tickets/{k}/fields", headers=h("agent"), json={"values": {
            "risk_notes": "Customer on legacy tenant", "regions": ["US", "EU", "EU"],
            "tech_owner": str(world.users["dev"])}})
        assert r.status_code == 200, r.text
        vals = {f["key"]: f["value"] for f in r.json()}
        assert vals["regions"] == ["EU", "US"] and vals["po_number"] == "PO-77"
        # The customer never sees internal values — neither via the API nor via RLS.
        cust = {f["key"]: f["value"] for f in (await client.get(f"/api/v1/tickets/{k}/fields", headers=h("alice"))).json()}
        assert cust == {"po_number": "PO-77", "site": "Prod"}
        assert (await client.put(f"/api/v1/tickets/{k}/fields", headers=h("alice"),
                                 json={"values": {"risk_notes": "x"}})).status_code == 422
        assert (await client.put(f"/api/v1/tickets/{k}/fields", headers=h("alice"),
                                 json={"values": {"site": "Staging"}})).status_code == 200
        # Another tenant cannot see the item or its values.
        assert (await client.get(f"/api/v1/tickets/{k}/fields", headers=h("bob"))).status_code == 404
        # Search by custom field: staff by internal field, customers only by visible ones.
        found = (await client.post("/api/v1/tickets/search", headers=h("agent"),
                                   json={"fields": {"regions": "EU", "risk_notes": "LEGACY"}})).json()["items"]
        assert [i["key"] for i in found] == [k]
        assert (await client.post("/api/v1/tickets/search", headers=h("alice"),
                                   json={"fields": {"risk_notes": "legacy"}})).json()["items"] == []
        assert [i["key"] for i in (await client.post("/api/v1/tickets/search", headers=h("alice"),
                json={"fields": {"po_number": "po-77"}})).json()["items"]] == [k]
        # Governance of definitions: options in use stay, exposing internal values needs confirmation.
        r = await client.patch(f"/api/v1/fields/{regions['id']}", headers=h("admin"), json={"options": ["EU", "APAC"]})
        assert r.status_code == 409 and "US" in r.text
        r = await client.patch(f"/api/v1/fields/{notes['id']}", headers=h("admin"), json={"audience": "customer"})
        assert r.status_code == 409
        r = await client.patch(f"/api/v1/fields/{regions['id']}", headers=h("admin"),
                               json={"options": ["EU", "US", "APAC", "LATAM"], "label": "Regions served"})
        assert r.status_code == 200 and r.json()["label"] == "Regions served"
        # Clearing a value removes it; everything is audited.
        await client.put(f"/api/v1/tickets/{k}/fields", headers=h("agent"), json={"values": {"risk_notes": ""}})
        n = await owner.fetchval("SELECT count(*) FROM ticket_field_values WHERE ticket_id = $1", uuid.UUID(t["id"]))
        assert n == 4
        acts = [r["action"] for r in await owner.fetch(
            "SELECT action FROM audit_logs WHERE entity_id = $1 AND action = 'ticket.fields'", uuid.UUID(t["id"]))]
        assert len(acts) == 4        # create, staff edit, customer edit, clear
        assert await owner.fetchval("SELECT count(*) FROM audit_logs WHERE action IN ('field.create', 'field.update')") >= 6
        # Automated intake (QA defects, e-mail) is not blocked by required fields; archived fields drop out.
        await _archive(client, h, po)
        assert (await client.post("/api/v1/tickets", headers=h("alice"), json=base)).status_code == 201
    finally:
        await _archive(client, h, po, env, notes, regions, owner_f)


async def test_workflow_rules_only_tighten_the_lifecycle(client, h, world, owner):
    wf = f"/api/v1/projects/{world.project}/workflow"
    cur = await client.get(wf, headers=h("agent"))
    assert cur.status_code == 200, cur.text
    cur = cur.json()
    ver0 = cur["version"]
    assert any(b["key"] == "in_verification>verified" and "Separation of duties" in b["guards"] for b in cur["base"])
    note = await _field(client, h, world, key="triage_note", label="Triage note", field_type="text")
    try:
        # Rules can never loosen or break the lifecycle.
        bad = {"transitions": {"closed>reopened": {"disabled": True},
                               "new>verified": {"require_reason": True},
                               "new>triaged": {"roles": ["support_agent", "qa_engineer"]},
                               "in_progress>resolved": {"disabled": True}, "in_progress>blocked": {"disabled": True},
                               "in_progress>waiting_for_reporter": {"disabled": True}},
               "statuses": {"assigned": {"require_fields": ["no_such_field"]}}}
        probs = (await client.post(f"{wf}/validate", headers=h("admin"), json={"rules": bad})).json()["problems"]
        text = " | ".join(probs)
        for frag in ("closed>reopened: protected", "new>verified: not a transition", "qa_engineer",
                     "no_such_field", "could never be finished"):
            assert frag in text, (frag, text)
        assert (await client.put(wf, headers=h("admin"), json={"rules": bad})).status_code == 422
        assert (await client.put(wf, headers=h("agent"), json={"rules": {}})).status_code == 403

        rules = {"statuses": {"in_verification": {"label": "UAT"}},
                 "transitions": {"new>rejected": {"disabled": True},
                                 "new>triaged": {"require_fields": ["triage_note"], "require_reason": True},
                                 "triaged>in_analysis": {"roles": ["solution_architect"]}}}
        r = await client.put(wf, headers=h("admin"), json={"rules": rules, "note": "Stricter intake", "base_version": ver0})
        assert r.status_code == 200, r.text
        assert r.json()["version"] == ver0 + 1
        assert (await client.put(wf, headers=h("admin"), json={"rules": {}, "base_version": ver0})).status_code == 409

        t = (await client.post("/api/v1/tickets", headers=h("alice"), json={
            "project_id": str(world.project), "title": "Workflow rules", "description": "x"})).json()
        k = t["key"]
        st = (await client.get(f"/api/v1/tickets/{k}", headers=h("agent"))).json()
        assert "rejected" not in st["allowed_transitions"] and "triaged" in st["allowed_transitions"]
        assert st["status_labels"] == {"in_verification": "UAT"}
        r = await client.post(f"/api/v1/tickets/{k}/transitions", headers=h("agent"),
                              json={"to_status": "rejected", "reason": "Out of scope"})
        assert r.status_code == 400 and "disabled" in r.text
        r = await client.post(f"/api/v1/tickets/{k}/transitions", headers=h("agent"),
                              json={"to_status": "triaged", "severity": "high", "priority": "p2"})
        assert r.status_code == 422 and "Triage note" in r.text and "reason" in r.text
        await client.put(f"/api/v1/tickets/{k}/fields", headers=h("agent"), json={"values": {"triage_note": "Checked logs"}})
        r = await client.post(f"/api/v1/tickets/{k}/transitions", headers=h("agent"),
                              json={"to_status": "triaged", "severity": "high", "priority": "p2", "reason": "Reproduced"})
        assert r.status_code == 200, r.text
        # Narrowed roles: support may no longer start analysis in this project; the architect still can.
        assert (await client.post(f"/api/v1/tickets/{k}/transitions", headers=h("agent"),
                                  json={"to_status": "in_analysis"})).status_code == 403
        assert (await client.post(f"/api/v1/tickets/{k}/transitions", headers=h("architect"),
                                  json={"to_status": "in_analysis"})).status_code == 200
        # A field required by the rules cannot be archived; history and audit are kept.
        assert (await client.patch(f"/api/v1/fields/{note['id']}", headers=h("admin"),
                                   json={"is_active": False})).status_code == 409
        hist = (await client.get(f"{wf}/history", headers=h("agent"))).json()
        assert hist[0]["version"] == ver0 + 1 and hist[0]["note"] == "Stricter intake"
        assert await owner.fetchval("SELECT count(*) FROM audit_logs WHERE action = 'workflow.update'") >= 1
        assert (await client.get(wf, headers=h("alice"))).status_code == 404
    finally:
        await client.put(wf, headers=h("admin"), json={"rules": {}, "note": "test reset"})
        await _archive(client, h, note)
