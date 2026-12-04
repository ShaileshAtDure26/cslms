"""Phase 8.6: import from a Jira CSV export and from a mapped CSV."""

from __future__ import annotations

import json
import uuid

import pytest

pytestmark = pytest.mark.asyncio(loop_scope="session")

JIRA_CSV = (
    b"Issue key,Issue id,Parent id,Summary,Issue Type,Priority,Status,Labels,Labels,Description,Comment,"
    b"Custom field (Story Points),Attachment\n"
    b"PAY-1,10001,,Payments platform,Epic,High,In Progress,payments,,Epic for payments,,,\n"
    b'PAY-2,10002,10001,Card refunds,Story,Medium,Done,payments,Back End,Refund a card payment,'
    b'"21/Nov/26 9:00 AM;557058:abc;Looks good to me",5,"21/Nov/26;jdoe;spec.pdf;https://acme.atlassian.net/secure/attachment/1/spec.pdf"\n'
    b"PAY-3,10003,10002,Refund API endpoint,Sub-task,Low,To Do,,,,,,\n"
    b"PAY-4,10004,,,Bug,Low,Open,,,,,,\n"
)


async def _project(owner, world, key: str) -> uuid.UUID:
    pid = uuid.uuid4()
    await owner.execute("INSERT INTO projects (id, organization_id, key, name) VALUES ($1, $2, $3, $4)",
                        pid, world.internal_org, key, f"{key} import test")
    return pid


async def _imp(client, h, pid, who="lead", content=JIRA_CSV, **form):
    data = {"source": "jira", "dry_run": "true", **form}
    return await client.post(f"/api/v1/projects/{pid}/import", headers=h(who), data=data,
                             files={"file": ("export.csv", content, "text/csv")})


async def test_jira_import_dry_run_then_real_then_idempotent(client, h, world, owner):
    pid = await _project(owner, world, "IMPA")
    dry = await _imp(client, h, pid)
    assert dry.status_code == 200, dry.text
    d = dry.json()
    assert d["would_create"] == 3 and d["errors"] == [{"row": 5, "error": "missing title"}]
    assert d["by_type"] == {"epic": 1, "story": 1, "subtask": 1}
    assert d["by_status"] == {"in_progress": 1, "closed": 1, "triaged": 1}
    story = next(x for x in d["preview"] if x["display_key"] == "PAY-2")
    assert story["labels"] == ["payments", "back-end"] and story["story_points"] == "5" and story["comments"] == 1
    assert await owner.fetchval("SELECT count(*) FROM tickets WHERE project_id = $1", pid) == 0       # nothing written

    real = (await _imp(client, h, pid, dry_run="false")).json()
    assert real["created"] == 3 and real["linked_parents"] == 1         # story -> epic; sub-task under a story is not allowed
    keys = {c["source_key"]: c["key"] for c in real["created_keys"]}
    assert keys["PAY-2"].startswith("IMPA-")
    t = (await client.get(f"/api/v1/tickets/{keys['PAY-2']}", headers=h("dev"))).json()
    epic = (await client.get(f"/api/v1/tickets/{keys['PAY-1']}", headers=h("dev"))).json()
    assert t["status"] == "closed" and t["parent_id"] == epic["id"] and Number(t["story_points"]) == 5
    assert "Imported from Jira PAY-2" in t["description"] and "spec.pdf" in t["description"]
    hist = (await client.get(f"/api/v1/tickets/{keys['PAY-2']}/transitions", headers=h("dev"))).json()
    assert hist[0]["reason"] == "imported from Jira PAY-2" and hist[-1]["reason"] == "imported (source status: Done)"
    notes = (await client.get(f"/api/v1/tickets/{keys['PAY-2']}/comments", headers=h("dev"))).json()
    assert notes[0]["audience"] == "internal" and "Looks good to me" in notes[0]["content"]
    assert await owner.fetchval("SELECT count(*) FROM audit_logs WHERE action = 'ticket.import' "
                                "AND entity_id = $1", uuid.UUID(t["id"])) == 1

    again = (await _imp(client, h, pid, dry_run="false")).json()
    assert again["created"] == 0 and again["skipped_already_imported"] == 3


def Number(x):  # noqa: N802 — mirrors JS Number() for readability in assertions
    return float(x)


async def test_csv_mapping_into_customer_org_and_permissions(client, h, world, owner):
    pid = await _project(owner, world, "IMPB")
    csv_ = b"Ref,Title,Kind,Sev,State\nX-1,Printer offline,Bug,Highest,Open\nX-2,Need new user,Service Request,Low,Closed\n"
    mapping = json.dumps({"title": "Title", "type": "Kind", "priority": "Sev", "status": "State", "external_key": "Ref"})
    # Engineering leads import internal work only; developers cannot import
    assert (await _imp(client, h, pid, who="dev", content=csv_, source="csv", mapping=mapping)).status_code == 403
    assert (await _imp(client, h, pid, who="lead", content=csv_, source="csv", mapping=mapping,
                       organization_id=str(world.org_a))).status_code == 403
    assert (await _imp(client, h, pid, who="alice", content=csv_, source="csv", mapping=mapping)).status_code == 404
    # Customer org must subscribe to the project
    r = await _imp(client, h, pid, who="admin", content=csv_, source="csv", mapping=mapping, organization_id=str(world.org_a))
    assert r.status_code == 422 and "subscribe" in r.text
    await owner.execute("INSERT INTO project_customers (project_id, organization_id) VALUES ($1, $2)", pid, world.org_a)
    bad = await _imp(client, h, pid, who="admin", content=csv_, source="csv",
                     mapping=json.dumps({"title": "Nope"}), organization_id=str(world.org_a))
    assert bad.status_code == 422 and "Nope" in bad.text
    assert (await _imp(client, h, pid, who="admin", content=csv_, source="csv", mapping="{}")).status_code == 422
    # Needs an active standard/P1 SLA policy (another test may already have created one).
    existing = await owner.fetchrow("""SELECT id, is_active FROM sla_policies
                                       WHERE tenant_tier = 'standard' AND priority = 'p1' AND component_id IS NULL""")
    if existing:
        pol, was_active = existing["id"], existing["is_active"]
        await owner.execute("UPDATE sla_policies SET is_active = true WHERE id = $1", pol)
    else:
        pol, was_active = await owner.fetchval("""INSERT INTO sla_policies (name, tenant_tier, priority,
            first_response_minutes, resolution_minutes) VALUES ('import test', 'standard', 'p1', 60, 480)
            RETURNING id"""), False
    try:
        ok = (await _imp(client, h, pid, who="admin", content=csv_, source="csv", mapping=mapping,
                         organization_id=str(world.org_a), dry_run="false")).json()
    finally:
        await owner.execute("UPDATE sla_policies SET is_active = $2 WHERE id = $1", pol, was_active)
    assert ok["created"] == 2 and ok["by_type"] == {"defect": 1, "request": 1} and ok["by_status"] == {"new": 1, "closed": 1}
    k1 = next(c["key"] for c in ok["created_keys"] if c["source_key"] == "X-1")
    assert k1.startswith("ACME-")                                    # customer-scoped key
    assert (await client.get(f"/api/v1/tickets/{k1}", headers=h("alice"))).status_code in (200, 404)
    assert (await client.get(f"/api/v1/tickets/{k1}", headers=h("andy_mgr"))).json()["stage"] == "Submitted"
    assert await owner.fetchval("""SELECT count(*) FROM sla_clocks c JOIN tickets t ON t.id = c.ticket_id
                                   WHERE t.key = $1""", k1) >= 1      # live SLA for the open customer item
    assert (await client.get(f"/api/v1/tickets/{k1}", headers=h("bob"))).status_code == 404        # other tenant


async def test_minimal_jira_export_is_accepted(client, h, world, owner):
    pid = await _project(owner, world, "IMPC")
    minimal = b"Issue key,Summary,Issue Type,Status\nOPS-1,Rotate keys,Task,Done\n"
    r = await _imp(client, h, pid, content=minimal)
    assert r.status_code == 200, r.text
    assert r.json()["would_create"] == 1 and r.json()["by_status"] == {"closed": 1}
    nojira = await _imp(client, h, pid, content=b"Title,State\nx,Open\n")
    assert nojira.status_code == 422 and "Summary" in nojira.text
