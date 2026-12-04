"""Release management & deployment (REL-01..05, QA-08).

* Readiness auditor (REL-02): every manifest item Verified (or already
  Released/Closed); CCB sign-off present where the risk rules required it;
  no open Critical/High defects linked to the scope; passing test evidence.
  Approval is refused unless all checks pass, and the report is frozen on the
  release (who/when/what) for audit.
* Production deployment (REL-04) releases every manifest item through the normal
  workflow (customers are notified by the outbox) and writes an immutable
  deployment record with the frozen manifest + SHA-256 (REL-05).
* Customer release notes (REL-03) are rendered PER TENANT: the curated general
  notes plus only that customer's own items; internal items are never shown and
  security-sensitive changes are summarised without detail.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError

from app.core.audit import audit, emit
from app.core.db import elevated
from app.core.errors import Conflict, NotFound, Unprocessable
from app.core.principal import Ctx, RequestContext
from app.core.sanitize import clean_text
from app.models import Status, Ticket
from app.modules.qa.router import RunIn, create_run
from app.modules.tickets import service as tickets
from app.modules.workflow.fsm import RISK_CCB_THRESHOLD, TransitionInput
from app.modules.workflow.service import transition

router = APIRouter(prefix="/api/v1", tags=["releases"])
DONE_FOR_RELEASE = ("verified", "released", "closed")
OPEN_DEFECT = ("verified", "released", "closed", "rejected", "duplicate")   # NOT in these = open
EDITABLE = ("planning", "readiness_review")


class _In(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class ReleaseIn(_In):
    version: str = Field(min_length=1, max_length=50, pattern=r"^[A-Za-z0-9._\-+]+$")
    name: str = Field(default="", max_length=255)
    release_branch: str | None = Field(default=None, max_length=255)
    target_date: dt.date | None = None


class ReleasePatch(_In):
    name: str | None = Field(default=None, max_length=255)
    release_branch: str | None = Field(default=None, max_length=255)
    target_date: dt.date | None = None
    notes_public: str | None = Field(default=None, max_length=50_000)     # curated, shown to every customer
    notes_internal: str | None = Field(default=None, max_length=100_000)


class ItemsIn(_In):
    tickets: list[str] = Field(min_length=1, max_length=200)


class StatusIn(_In):
    to: Literal["planning", "readiness_review", "approved", "cancelled"]


class DeploymentIn(_In):
    environment_id: UUID
    build_id: UUID
    external_ref: str | None = Field(default=None, max_length=255)


# ----------------------------------------------------------------- helpers --

async def _release(ctx: Ctx, release_id: UUID, perm: str, *, lock: bool = False) -> dict:
    p = ctx.principal
    if p.is_customer:
        raise NotFound()
    sql = """
        SELECT r.id, r.project_id, r.version, r.name, r.status::text AS status, r.release_branch, r.target_date,
               r.released_at, r.notes_public, r.notes_internal, r.readiness_report, r.approved_by, r.approved_at,
               r.created_at, p.key AS project_key, p.name AS project_name
          FROM releases r JOIN projects p ON p.id = r.project_id WHERE r.id = :r"""
    stmt = text(sql + (" FOR UPDATE OF r" if lock else ""))  # noqa: S608 — constant SQL + constant lock suffix
    row = (await ctx.db.execute(stmt, {"r": release_id})).mappings().first()
    if row is None or (p.project_ids is not None and row["project_id"] not in p.project_ids):
        raise NotFound()
    p.require(perm, project_id=row["project_id"])
    return dict(row)


async def _items(db, release_id: UUID) -> list[dict]:
    rows = (await db.execute(text("""
        SELECT t.id, t.key, t.title, t.type::text AS type, t.status::text AS status, t.severity::text AS severity,
               t.organization_id, o.name AS organization_name, o.kind::text AS org_kind, t.arch_risk_score,
               t.is_breaking_change, t.customer_resolution_summary, s.security_impact::text AS security_impact
          FROM release_items ri JOIN tickets t ON t.id = ri.ticket_id
          JOIN organizations o ON o.id = t.organization_id
          LEFT JOIN requirement_specs s ON s.ticket_id = t.id
         WHERE ri.release_id = :r ORDER BY t.key"""), {"r": release_id})).mappings().all()
    return [dict(r) for r in rows]


async def readiness(db, release_id: UUID) -> dict:
    items = await _items(db, release_id)
    ids = [i["id"] for i in items]
    checks = []

    def check(key: str, label: str, blockers: list[str]) -> None:
        checks.append({"key": key, "label": label, "passed": not blockers, "blockers": blockers})

    check("scope", "Release manifest has scope", [] if items else ["The manifest is empty"])
    check("verified", "100% of scope items are Verified",
          [f"{i['key']} is {i['status']}" for i in items if i["status"] not in DONE_FOR_RELEASE])
    needs_ccb = [i for i in items if i["is_breaking_change"] or i["arch_risk_score"] > RISK_CCB_THRESHOLD]
    ccb_ok = set()
    if needs_ccb:
        ccb_ok = set((await db.execute(text("""
            SELECT DISTINCT ticket_id FROM ccb_reviews WHERE ticket_id = ANY(:ids)
               AND status IN ('approved', 'conditionally_approved')"""),
            {"ids": [i["id"] for i in needs_ccb]})).scalars())
    check("ccb", "CCB sign-off for high-risk / breaking items",
          [f"{i['key']} (risk {i['arch_risk_score']}) has no CCB approval" for i in needs_ccb if i["id"] not in ccb_ok])
    defects = (await db.execute(text("""
        SELECT DISTINCT d.key, d.severity::text AS severity, d.status::text AS status FROM tickets d
         WHERE d.type IN ('defect', 'incident') AND d.severity IN ('critical', 'high')
           AND NOT (d.status::text = ANY(:closed))
           AND (d.id IN (SELECT source_id FROM ticket_links WHERE target_id = ANY(:ids)
                         UNION SELECT target_id FROM ticket_links WHERE source_id = ANY(:ids)
                         UNION SELECT defect_ticket_id FROM test_results WHERE ticket_id = ANY(:ids)
                               AND defect_ticket_id IS NOT NULL)
                OR d.fix_release_id = :r)
         ORDER BY d.key"""), {"ids": ids or [None], "closed": list(OPEN_DEFECT), "r": release_id})).mappings().all()
    check("defects", "Zero open Critical/High defects linked to the scope",
          [f"{d['key']} ({d['severity']}, {d['status']})" for d in defects])
    evidence = []
    for i in items:
        if i["type"] in ("epic",):
            continue
        last = (await db.execute(text("""
            SELECT outcome::text FROM test_results tr
             WHERE tr.ticket_id = :t OR (tr.ticket_id IS NULL AND tr.test_case_id IN
                   (SELECT test_case_id FROM test_case_links WHERE ticket_id = :t))
             ORDER BY executed_at DESC LIMIT 1"""), {"t": i["id"]})).scalar_one_or_none()
        if last != "passed":
            evidence.append(f"{i['key']}: {'no test evidence' if last is None else 'latest test ' + last}")
    check("tests", "Passing test evidence for every item", evidence)
    return {"ready": all(c["passed"] for c in checks), "checks": checks, "items": len(items),
            "evaluated_at": dt.datetime.now(dt.UTC).isoformat()}


def _security_sensitive(i: dict) -> bool:
    return (i.get("security_impact") or "none") in ("medium", "high")


def customer_notes(rel: dict, items: list[dict], org_id: UUID) -> dict:
    """REL-03: curated general notes + this customer's own items only."""
    own = [i for i in items if i["organization_id"] == org_id and i["org_kind"] == "customer"]
    enh = [i for i in own if i["type"] in ("enhancement", "request") and not _security_sensitive(i)]
    fixes = [i for i in own if i["type"] in ("defect", "incident") and not _security_sensitive(i)]
    sec = [i for i in own if _security_sensitive(i)]
    line = lambda i: {"key": i["key"], "summary": i["customer_resolution_summary"] or i["title"]}  # noqa: E731
    return {"version": rel["version"], "name": rel["name"], "released_at": rel.get("released_at"),
            "general": rel["notes_public"] or "", "enhancements": [line(i) for i in enh],
            "fixes": [line(i) for i in fixes],
            "security": f"{len(sec)} security improvement(s) affecting your organization" if sec else None}


def internal_notes(rel: dict, items: list[dict]) -> str:
    out = [f"# {rel['project_key']} {rel['version']}{' — ' + rel['name'] if rel['name'] else ''}", ""]
    groups = {"Customer enhancements": ("enhancement", "request"), "Fixes": ("defect", "incident"),
              "Engineering work": ("epic", "story", "task", "subtask")}
    for title, types in groups.items():
        rows = [i for i in items if i["type"] in types]
        if rows:
            out += [f"## {title}", *[f"- {i['key']} {i['title']} [{i['status']}]"
                                      f"{' · ' + i['organization_name'] if i['org_kind'] == 'customer' else ''}"
                                      f"{' · risk ' + str(i['arch_risk_score']) if i['arch_risk_score'] else ''}"
                                      for i in rows], ""]
    return "\n".join(out).strip()


# -------------------------------------------------------------- endpoints --

@router.post("/projects/{project_id}/releases", status_code=status.HTTP_201_CREATED)
async def create_release(ctx: Ctx, project_id: UUID, body: ReleaseIn):
    ctx.principal.require("release.manage", project_id=project_id)
    if not (await ctx.db.execute(text("SELECT 1 FROM projects WHERE id = :p"), {"p": project_id})).first():
        raise NotFound()
    try:
        rid = (await ctx.db.execute(text("""
            INSERT INTO releases (project_id, version, name, release_branch, target_date, created_by)
            VALUES (:p, :v, :n, :b, :d, :by) RETURNING id"""),
            {"p": project_id, "v": body.version, "n": clean_text(body.name), "b": body.release_branch,
             "d": body.target_date, "by": ctx.principal.user_id})).scalar_one()
    except IntegrityError:
        raise Conflict("This version already exists for the project") from None
    await audit(ctx.db, actor_id=ctx.principal.user_id, actor_kind=ctx.principal.kind, action="release.create",
                entity_type="release", entity_id=rid, organization_id=None, after=body.model_dump(mode="json"), ip=ctx.ip)
    return await get_release(ctx, rid)


@router.get("/projects/{project_id}/releases")
async def list_releases(ctx: Ctx, project_id: UUID):
    ctx.principal.require("ticket.read_internal", project_id=project_id)
    rows = (await ctx.db.execute(text("""
        SELECT r.id, r.version, r.name, r.status::text AS status, r.target_date, r.released_at,
               count(ri.ticket_id) AS items
          FROM releases r LEFT JOIN release_items ri ON ri.release_id = r.id
         WHERE r.project_id = :p GROUP BY r.id ORDER BY r.created_at DESC"""), {"p": project_id})).mappings()
    return [dict(r) for r in rows]


@router.get("/releases/{release_id}")
async def get_release(ctx: Ctx, release_id: UUID):
    rel = await _release(ctx, release_id, "ticket.read_internal")
    items = await _items(ctx.db, release_id)
    deps = (await ctx.db.execute(text("""
        SELECT d.id, e.name AS environment, e.kind::text AS environment_kind, d.git_sha, d.image_digest,
               d.deployed_at, d.manifest_sha256, d.external_ref
          FROM deployments d JOIN environments e ON e.id = d.environment_id
         WHERE d.release_id = :r ORDER BY d.deployed_at"""), {"r": release_id})).mappings().all()
    return {**rel, "items": [{k: v for k, v in i.items() if k not in ("customer_resolution_summary",)} for i in items],
            "deployments": [dict(d) for d in deps]}


@router.patch("/releases/{release_id}")
async def patch_release(ctx: Ctx, release_id: UUID, body: ReleasePatch):
    rel = await _release(ctx, release_id, "release.manage", lock=True)
    if rel["status"] in ("released", "cancelled"):
        raise Conflict("A released or cancelled release is read-only")
    ch = body.model_dump(exclude_unset=True)
    params = {k: (clean_text(v) if isinstance(v, str) else v) for k, v in ch.items()}
    await ctx.db.execute(text("""
        UPDATE releases SET name = COALESCE(:name, name), release_branch = COALESCE(:release_branch, release_branch),
               target_date = COALESCE(:target_date, target_date), notes_public = COALESCE(:notes_public, notes_public),
               notes_internal = COALESCE(:notes_internal, notes_internal) WHERE id = :id"""),
        {"id": release_id, **{k: params.get(k) for k in ReleasePatch.model_fields}})
    return await get_release(ctx, release_id)


@router.post("/releases/{release_id}/items", status_code=status.HTTP_201_CREATED)
async def add_items(ctx: Ctx, release_id: UUID, body: ItemsIn):
    rel = await _release(ctx, release_id, "release.manage", lock=True)
    if rel["status"] not in EDITABLE:
        raise Conflict("Scope can only change while planning or in readiness review")
    added = []
    for ref in dict.fromkeys(body.tickets):
        t = await tickets.resolve(ctx, ref.strip())
        if t.project_id != rel["project_id"]:
            raise Unprocessable(f"{t.key} belongs to another project")
        await ctx.db.execute(text("INSERT INTO release_items (release_id, ticket_id, added_by) VALUES (:r, :t, :u) "
                                  "ON CONFLICT DO NOTHING"), {"r": release_id, "t": t.id, "u": ctx.principal.user_id})
        t.fix_release_id = release_id
        if not t.fix_version:
            t.fix_version = rel["version"]
        added.append(t.key)
    await ctx.db.flush()
    if rel["status"] == "readiness_review":           # scope change invalidates a review in progress
        await ctx.db.execute(text("UPDATE releases SET status = 'planning' WHERE id = :r"), {"r": release_id})
    await audit(ctx.db, actor_id=ctx.principal.user_id, actor_kind=ctx.principal.kind, action="release.scope_add",
                entity_type="release", entity_id=release_id, organization_id=None, after={"added": added}, ip=ctx.ip)
    return {"added": added}


@router.delete("/releases/{release_id}/items/{ticket_id}", status_code=204, response_model=None)
async def remove_item(ctx: Ctx, release_id: UUID, ticket_id: UUID) -> None:
    rel = await _release(ctx, release_id, "release.manage", lock=True)
    if rel["status"] not in EDITABLE:
        raise Conflict("Scope can only change while planning or in readiness review")
    res = await ctx.db.execute(text("DELETE FROM release_items WHERE release_id = :r AND ticket_id = :t RETURNING 1"),
                               {"r": release_id, "t": ticket_id})
    if res.first() is None:
        raise NotFound()
    await ctx.db.execute(text("UPDATE tickets SET fix_release_id = NULL WHERE id = :t AND fix_release_id = :r"),
                         {"t": ticket_id, "r": release_id})
    await ctx.db.execute(text("UPDATE releases SET status = 'planning' WHERE id = :r AND status = 'readiness_review'"),
                         {"r": release_id})


@router.get("/releases/{release_id}/readiness", summary="REL-02 readiness audit")
async def get_readiness(ctx: Ctx, release_id: UUID):
    await _release(ctx, release_id, "ticket.read_internal")
    return await readiness(ctx.db, release_id)


@router.post("/releases/{release_id}/status")
async def set_status(ctx: Ctx, release_id: UUID, body: StatusIn):
    rel = await _release(ctx, release_id, "release.manage", lock=True)
    allowed = {"planning": {"readiness_review", "cancelled"}, "readiness_review": {"planning", "approved", "cancelled"},
               "approved": {"planning", "cancelled"}}
    if body.to not in allowed.get(rel["status"], set()):
        raise Conflict(f"A {rel['status']} release cannot move to {body.to}")
    report = None
    if body.to == "approved":
        report = await readiness(ctx.db, release_id)
        if not report["ready"]:
            raise Conflict("Release readiness checks failed: " + "; ".join(
                b for c in report["checks"] for b in c["blockers"])[:900])
    await ctx.db.execute(text("""
        UPDATE releases SET status = CAST(:s AS release_status),
               readiness_report = CASE WHEN :s = 'approved' THEN CAST(:rep AS jsonb) ELSE readiness_report END,
               approved_by = CASE WHEN :s = 'approved' THEN CAST(:by AS uuid) ELSE NULL END,
               approved_at = CASE WHEN :s = 'approved' THEN now() ELSE NULL END
         WHERE id = :r"""), {"s": body.to, "rep": json.dumps(report), "by": str(ctx.principal.user_id),
                             "r": release_id})
    await audit(ctx.db, actor_id=ctx.principal.user_id, actor_kind=ctx.principal.kind, action=f"release.{body.to}",
                entity_type="release", entity_id=release_id, organization_id=None,
                after={"from": rel["status"], "readiness": report}, ip=ctx.ip)
    return await get_release(ctx, release_id)


@router.post("/releases/{release_id}/notes/generate", summary="REL-03: (re)generate internal notes from scope")
async def generate_notes(ctx: Ctx, release_id: UUID):
    rel = await _release(ctx, release_id, "release.manage", lock=True)
    notes = internal_notes(rel, await _items(ctx.db, release_id))
    await ctx.db.execute(text("UPDATE releases SET notes_internal = :n WHERE id = :r"), {"n": notes, "r": release_id})
    return {"notes_internal": notes}


@router.get("/releases/{release_id}/notes", summary="Release notes (internal, or customer preview for one org)")
async def notes(ctx: Ctx, release_id: UUID, audience: Literal["internal", "customer"] = "internal",
                org_id: UUID | None = None):
    rel = await _release(ctx, release_id, "ticket.read_internal")
    items = await _items(ctx.db, release_id)
    if audience == "internal":
        return {"version": rel["version"], "notes": rel["notes_internal"] or internal_notes(rel, items)}
    if org_id is None:
        raise Unprocessable("org_id is required for a customer preview")
    return customer_notes(rel, items, org_id)


@router.get("/portal/release-notes", summary="Customer: release notes of subscribed products (own items only)")
async def portal_notes(ctx: Ctx):
    p = ctx.principal
    if not p.is_customer:
        raise NotFound()
    async with elevated(ctx.db):   # releases are internal records; output is filtered to this tenant below
        rels = (await ctx.db.execute(text("""
            SELECT r.id, r.version, r.name, r.released_at, r.notes_public, p.key AS project_key, p.name AS project_name
              FROM releases r JOIN projects p ON p.id = r.project_id
              JOIN project_customers pc ON pc.project_id = p.id AND pc.organization_id = :o
             WHERE r.status = 'released' ORDER BY r.released_at DESC LIMIT 20"""),
            {"o": p.organization_id})).mappings().all()
        out = []
        for r in rels:
            n = customer_notes(dict(r), await _items(ctx.db, r["id"]), p.organization_id)
            out.append({"product": r["project_name"], **n})
    return out


@router.post("/releases/{release_id}/regression-run", status_code=status.HTTP_201_CREATED,
             summary="QA-08: compile regression suite for the manifest and open a planned run")
async def regression_run(ctx: Ctx, release_id: UUID):
    rel = await _release(ctx, release_id, "qa.execute")
    case_ids = (await ctx.db.execute(text("""
        WITH scope AS (SELECT ticket_id AS id FROM release_items WHERE release_id = :r),
             related AS (SELECT id FROM scope
                         UNION SELECT parent_id FROM tickets WHERE id IN (SELECT id FROM scope) AND parent_id IS NOT NULL
                         UNION SELECT target_id FROM ticket_links WHERE source_id IN (SELECT id FROM scope)
                         UNION SELECT source_id FROM ticket_links WHERE target_id IN (SELECT id FROM scope))
        SELECT DISTINCT c.id FROM test_cases c
         WHERE c.is_active AND c.project_id = :p
           AND (c.id IN (SELECT test_case_id FROM test_case_links WHERE ticket_id IN (SELECT id FROM related))
                OR c.suite_id IN (SELECT id FROM test_suites WHERE is_regression AND project_id = :p))"""),
        {"r": release_id, "p": rel["project_id"]})).scalars().all()
    if not case_ids:
        raise Unprocessable("No test cases are linked to this release's scope or regression suites")
    rid = await create_run(ctx, rel["project_id"], RunIn(name=f"Regression {rel['version']}", release_id=release_id,
                                                        case_ids=list(case_ids)), status_="planned")
    return {"run_id": rid, "cases": len(case_ids)}


def manifest_digest(manifest: dict) -> str:
    return hashlib.sha256(json.dumps(manifest, sort_keys=True, separators=(",", ":"), default=str).encode()).hexdigest()


async def _release_items_through_workflow(ctx: RequestContext, release_id: UUID) -> list[str]:
    released = []
    ids = (await ctx.db.execute(text("SELECT ticket_id FROM release_items WHERE release_id = :r"),
                                {"r": release_id})).scalars().all()
    for tid in ids:
        t = (await ctx.db.execute(select(Ticket).where(Ticket.id == tid).with_for_update())).scalar_one()
        if t.status == Status.verified:
            await transition(ctx, t, Status.released, TransitionInput(reason="Deployed to production (REL-04)"),
                             system_actor=True)
            released.append(t.key)
    return released


@router.post("/releases/{release_id}/deployments", status_code=status.HTTP_201_CREATED,
             summary="REL-04/05: record a deployment; production releases the scope")
async def deploy(ctx: Ctx, release_id: UUID, body: DeploymentIn):
    rel = await _release(ctx, release_id, "release.manage", lock=True)
    env = (await ctx.db.execute(text("SELECT id, name, kind::text AS kind, project_id FROM environments WHERE id = :e"),
                                {"e": body.environment_id})).mappings().first()
    build = (await ctx.db.execute(text("SELECT id, version, git_sha, image_digest, project_id FROM builds WHERE id = :b"),
                                  {"b": body.build_id})).mappings().first()
    if env is None or build is None or build["project_id"] != rel["project_id"] or \
            (env["project_id"] not in (None, rel["project_id"])):
        raise NotFound()
    production = env["kind"] == "production"
    if production and rel["status"] not in ("approved", "released"):
        raise Conflict("Only an approved release can be deployed to production (REL-02)")
    if rel["status"] in ("cancelled",):
        raise Conflict("Release is cancelled")
    items = await _items(ctx.db, release_id)
    if production and rel["status"] == "approved":
        not_ready = [i["key"] for i in items if i["status"] not in DONE_FOR_RELEASE]
        if not_ready:
            raise Conflict(f"Scope changed since approval; not verified: {', '.join(not_ready)}")
    runs = (await ctx.db.execute(text("SELECT id FROM test_runs WHERE release_id = :r OR build_id = :b ORDER BY started_at"),
                                 {"r": release_id, "b": body.build_id})).scalars().all()
    manifest = {"release": {"id": str(release_id), "project": rel["project_key"], "version": rel["version"]},
                "build": {"version": build["version"], "git_sha": build["git_sha"], "image_digest": build["image_digest"]},
                "environment": {"name": env["name"], "kind": env["kind"]},
                "items": [{"key": i["key"], "type": i["type"], "status": i["status"]} for i in items],
                "test_run_ids": [str(r) for r in runs], "readiness": rel["readiness_report"]}
    digest = manifest_digest(manifest)
    did = (await ctx.db.execute(text("""
        INSERT INTO deployments (release_id, environment_id, build_id, git_sha, image_digest, test_run_ids, manifest,
                                 manifest_sha256, deployed_by, external_ref)
        VALUES (:r, :e, :b, :sha, :dig, :runs, CAST(:m AS jsonb), :h, :by, :ext) RETURNING id"""),
        {"r": release_id, "e": env["id"], "b": build["id"], "sha": build["git_sha"], "dig": build["image_digest"],
         "runs": list(runs), "m": json.dumps(manifest, default=str), "h": digest, "by": ctx.principal.user_id,
         "ext": body.external_ref})).scalar_one()
    released: list[str] = []
    if production and rel["status"] == "approved":
        released = await _release_items_through_workflow(ctx, release_id)
        await ctx.db.execute(text("UPDATE releases SET status = 'released', released_at = now() WHERE id = :r"),
                             {"r": release_id})
        await emit(ctx.db, event_type="release.released", aggregate_type="release", aggregate_id=release_id,
                   organization_id=None, payload={"version": rel["version"]})
    await audit(ctx.db, actor_id=ctx.principal.user_id, actor_kind=ctx.principal.kind, action="release.deploy",
                entity_type="release", entity_id=release_id, organization_id=None,
                after={"environment": env["name"], "build": build["version"], "manifest_sha256": digest,
                       "released_items": released}, ip=ctx.ip)
    return {"id": did, "environment": env["name"], "production": production, "manifest_sha256": digest,
            "released_items": released}


@router.get("/releases/{release_id}/archive", summary="REL-05 immutable deployment archive with integrity check")
async def archive(ctx: Ctx, release_id: UUID):
    await _release(ctx, release_id, "ticket.read_internal")
    rows = (await ctx.db.execute(text("""
        SELECT d.id, d.deployed_at, d.git_sha, d.image_digest, d.test_run_ids, d.manifest, d.manifest_sha256,
               d.external_ref, u.display_name AS deployed_by
          FROM deployments d LEFT JOIN users u ON u.id = d.deployed_by WHERE d.release_id = :r ORDER BY d.deployed_at"""),
        {"r": release_id})).mappings().all()
    out = []
    for r in rows:
        m = r["manifest"] if isinstance(r["manifest"], dict) else json.loads(r["manifest"])
        out.append({**dict(r), "manifest": m, "integrity_ok": manifest_digest(m) == r["manifest_sha256"]})
    return out
