"""Quality assurance: test repository, runs, results, automated ingest, defects (QA-01..08)."""

from __future__ import annotations

import json
import re
from typing import Any, Literal
from uuid import UUID

from fastapi import APIRouter, Query, UploadFile, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from app.core.audit import audit, emit
from app.core.errors import Conflict, NotFound, Unprocessable
from app.core.principal import Ctx, RequestContext
from app.core.sanitize import clean_text
from app.models import Ticket, WorkItemType
from app.modules.qa.ingest import IngestError, parse_cucumber, parse_junit
from app.modules.tickets import schemas as tsc
from app.modules.tickets import service as tickets

router = APIRouter(prefix="/api/v1", tags=["qa"])
MAX_REPORT = 5 * 1024 * 1024
SHA_RE = re.compile(r"^[0-9a-f]{40}$")


class _In(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class Step(_In):
    action: str = Field(min_length=1, max_length=2000)
    expected: str = Field(default="", max_length=2000)


class SuiteIn(_In):
    name: str = Field(min_length=1, max_length=255)
    description: str = Field(default="", max_length=5000)
    is_regression: bool = False


class CaseIn(_In):
    title: str = Field(min_length=1, max_length=255)
    suite_id: UUID | None = None
    preconditions: str = Field(default="", max_length=10_000)
    steps: list[Step] = Field(default_factory=list, max_length=100)
    input_data: dict[str, Any] = Field(default_factory=dict)
    expected_result: str = Field(default="", max_length=10_000)
    automation_ref: str | None = Field(default=None, max_length=500)


class CasePatch(_In):
    version: int
    title: str | None = Field(default=None, min_length=1, max_length=255)
    suite_id: UUID | None = None
    preconditions: str | None = Field(default=None, max_length=10_000)
    steps: list[Step] | None = Field(default=None, max_length=100)
    input_data: dict[str, Any] | None = None
    expected_result: str | None = Field(default=None, max_length=10_000)
    automation_ref: str | None = Field(default=None, max_length=500)
    is_active: bool | None = None


class LinkIn(_In):
    ticket: str = Field(min_length=3, max_length=40)


class BuildIn(_In):
    version: str = Field(min_length=1, max_length=100)
    git_sha: str = Field(pattern=r"^[0-9a-f]{40}$")
    image_digest: str | None = Field(default=None, pattern=r"^sha256:[0-9a-f]{64}$")
    ci_url: str | None = Field(default=None, max_length=1024, pattern=r"^https://")


class RunIn(_In):
    name: str = Field(min_length=1, max_length=255)
    environment_id: UUID | None = None
    build_id: UUID | None = None
    release_id: UUID | None = None
    case_ids: list[UUID] = Field(default_factory=list, max_length=2000)


class ResultIn(_In):
    test_case_id: UUID
    outcome: Literal["passed", "failed", "blocked", "skipped"]
    ticket: str | None = Field(default=None, max_length=40)       # item being verified (QA-06)
    evidence: str = Field(default="", max_length=20_000)
    log_excerpt: str = Field(default="", max_length=20_000)
    duration_ms: int | None = Field(default=None, ge=0)
    create_defect: bool = True


# ----------------------------------------------------------------- helpers --

async def _project(ctx: Ctx, project_id: UUID, perm: str) -> dict:
    p = ctx.principal
    if p.is_customer:
        raise NotFound()
    p.require(perm, project_id=project_id)
    row = (await ctx.db.execute(text("SELECT id, key, organization_id FROM projects WHERE id = :p"),
                                {"p": project_id})).mappings().first()
    if row is None or (p.project_ids is not None and project_id not in p.project_ids):
        raise NotFound()
    return dict(row)


async def _case(ctx: Ctx, case_id: UUID, perm: str, *, lock: bool = False) -> dict:
    sql = """
        SELECT id, project_id, suite_id, key, title, preconditions, steps, input_data, expected_result, automation_ref,
               is_active, version, created_at, updated_at FROM test_cases WHERE id = :c"""
    row = (await ctx.db.execute(text(sql + (" FOR UPDATE" if lock else "")),  # noqa: S608 — constant lock suffix only
        {"c": case_id})).mappings().first()
    if row is None:
        raise NotFound()
    await _project(ctx, row["project_id"], perm)
    return dict(row)


async def _next_case_key(ctx: RequestContext) -> str:
    n = (await ctx.db.execute(text("""
        INSERT INTO key_counters (organization_id, prefix, next_value) VALUES (:o, 'TC', 2)
        ON CONFLICT (organization_id, prefix) DO UPDATE SET next_value = key_counters.next_value + 1
        RETURNING next_value - 1"""), {"o": ctx.principal.internal_org_id})).scalar_one()
    return f"TC-{n}"


async def _insert_case(ctx: RequestContext, project_id: UUID, body: CaseIn) -> dict:
    key = await _next_case_key(ctx)
    try:
        async with ctx.db.begin_nested():
            cid = (await ctx.db.execute(text("""
                INSERT INTO test_cases (project_id, suite_id, key, title, preconditions, steps, input_data,
                                        expected_result, automation_ref, created_by)
                VALUES (:p, :s, :k, :t, :pre, CAST(:steps AS jsonb), CAST(:inp AS jsonb), :exp, :ref, :by) RETURNING id"""),
                {"p": project_id, "s": body.suite_id, "k": key, "t": clean_text(body.title),
                 "pre": clean_text(body.preconditions), "steps": json.dumps([s.model_dump() for s in body.steps]),
                 "inp": json.dumps(body.input_data), "exp": clean_text(body.expected_result),
                 "ref": body.automation_ref, "by": ctx.principal.user_id})).scalar_one()
    except IntegrityError:
        raise Conflict("A test case with this automation reference already exists in the project") from None
    return {"id": cid, "key": key}


# -------------------------------------------------------- suites & cases ---

@router.post("/projects/{project_id}/test-suites", status_code=status.HTTP_201_CREATED)
async def create_suite(ctx: Ctx, project_id: UUID, body: SuiteIn):
    await _project(ctx, project_id, "qa.manage")
    try:
        sid = (await ctx.db.execute(text("""INSERT INTO test_suites (project_id, name, description, is_regression)
                                            VALUES (:p, :n, :d, :r) RETURNING id"""),
                                    {"p": project_id, "n": clean_text(body.name), "d": clean_text(body.description),
                                     "r": body.is_regression})).scalar_one()
    except IntegrityError:
        raise Conflict("Suite name already exists") from None
    return {"id": sid, **body.model_dump()}


@router.get("/projects/{project_id}/test-suites")
async def list_suites(ctx: Ctx, project_id: UUID):
    await _project(ctx, project_id, "ticket.read_internal")
    rows = (await ctx.db.execute(text("""
        SELECT s.id, s.name, s.description, s.is_regression, count(c.id) AS cases
          FROM test_suites s LEFT JOIN test_cases c ON c.suite_id = s.id AND c.is_active
         WHERE s.project_id = :p GROUP BY s.id ORDER BY s.name"""), {"p": project_id})).mappings()
    return [dict(r) for r in rows]


@router.post("/projects/{project_id}/test-cases", status_code=status.HTTP_201_CREATED)
async def create_case(ctx: Ctx, project_id: UUID, body: CaseIn):
    await _project(ctx, project_id, "qa.manage")
    created = await _insert_case(ctx, project_id, body)
    await audit(ctx.db, actor_id=ctx.principal.user_id, actor_kind=ctx.principal.kind, action="qa.case_create",
                entity_type="test_case", entity_id=created["id"], organization_id=None,
                after={"key": created["key"], "title": body.title}, ip=ctx.ip)
    return await _case(ctx, created["id"], "ticket.read_internal")


@router.get("/projects/{project_id}/test-cases")
async def list_cases(ctx: Ctx, project_id: UUID, suite_id: UUID | None = None,
                     q: str | None = Query(default=None, max_length=200), limit: int = Query(default=100, le=500)):
    await _project(ctx, project_id, "ticket.read_internal")
    rows = (await ctx.db.execute(text("""
        SELECT c.id, c.key, c.title, c.suite_id, c.automation_ref, c.is_active, c.version,
               (SELECT r.outcome::text FROM test_results r WHERE r.test_case_id = c.id
                 ORDER BY r.executed_at DESC LIMIT 1) AS last_outcome,
               (SELECT count(*) FROM test_case_links l WHERE l.test_case_id = c.id) AS linked_items
          FROM test_cases c
         WHERE c.project_id = :p AND (CAST(:s AS uuid) IS NULL OR c.suite_id = :s)
           AND (CAST(:q AS text) IS NULL OR c.title ILIKE '%' || :q || '%' OR c.key = upper(:q))
         ORDER BY c.created_at DESC LIMIT :n"""), {"p": project_id, "s": suite_id, "q": q, "n": limit})).mappings()
    return [dict(r) for r in rows]


@router.get("/test-cases/{case_id}")
async def get_case(ctx: Ctx, case_id: UUID):
    c = await _case(ctx, case_id, "ticket.read_internal")
    ids = (await ctx.db.execute(text("SELECT ticket_id FROM test_case_links WHERE test_case_id = :c"),
                                {"c": case_id})).scalars().all()
    links = (await ctx.db.execute(tickets.scoped_select(ctx).where(Ticket.id.in_(ids)))).scalars().all() if ids else []
    results = (await ctx.db.execute(text("""
        SELECT r.id, r.outcome::text AS outcome, r.executed_at, r.test_case_version, r.evidence, r.defect_ticket_id,
               tr.name AS run_name, tr.id AS run_id
          FROM test_results r JOIN test_runs tr ON tr.id = r.run_id
         WHERE r.test_case_id = :c ORDER BY r.executed_at DESC LIMIT 20"""), {"c": case_id})).mappings().all()
    return {**c, "linked_items": [{"id": t.id, "key": t.key, "title": t.title, "status": t.status.value} for t in links],
            "recent_results": [dict(r) for r in results]}


@router.patch("/test-cases/{case_id}")
async def update_case(ctx: Ctx, case_id: UUID, body: CasePatch):
    c = await _case(ctx, case_id, "qa.manage", lock=True)
    if c["version"] != body.version:
        raise Conflict("The test case was changed by someone else; reload and retry")
    ch = body.model_dump(exclude_unset=True, exclude={"version"})
    content = {"title", "preconditions", "steps", "input_data", "expected_result"} & ch.keys()
    params = {"id": case_id, "bump": 1 if content else 0, **{k: None for k in CasePatch.model_fields if k != "version"}}
    for k, v in ch.items():
        params[k] = clean_text(v) if isinstance(v, str) and k != "automation_ref" else v
    params["steps"] = json.dumps([s if isinstance(s, dict) else s.model_dump() for s in ch["steps"]]) if "steps" in ch else None
    params["input_data"] = json.dumps(ch["input_data"]) if "input_data" in ch else None
    try:
        await ctx.db.execute(text("""
            UPDATE test_cases SET title = COALESCE(:title, title), suite_id = COALESCE(:suite_id, suite_id),
                preconditions = COALESCE(:preconditions, preconditions),
                steps = COALESCE(CAST(:steps AS jsonb), steps), input_data = COALESCE(CAST(:input_data AS jsonb), input_data),
                expected_result = COALESCE(:expected_result, expected_result),
                automation_ref = COALESCE(:automation_ref, automation_ref), is_active = COALESCE(:is_active, is_active),
                version = version + :bump, updated_at = clock_timestamp()
             WHERE id = :id"""), params)
    except IntegrityError:
        raise Conflict("Automation reference already used in this project") from None
    return await get_case(ctx, case_id)


@router.post("/test-cases/{case_id}/links", status_code=status.HTTP_201_CREATED,
             summary="QA-02: link a test case to a requirement/story/defect (bi-directional)")
async def link_case(ctx: Ctx, case_id: UUID, body: LinkIn):
    await _case(ctx, case_id, "qa.manage")
    t = await tickets.resolve(ctx, body.ticket)
    await ctx.db.execute(text("INSERT INTO test_case_links (test_case_id, ticket_id) VALUES (:c, :t) "
                              "ON CONFLICT DO NOTHING"), {"c": case_id, "t": t.id})
    return {"test_case_id": case_id, "ticket": t.key}


@router.delete("/test-cases/{case_id}/links/{ticket_id}", status_code=204, response_model=None)
async def unlink_case(ctx: Ctx, case_id: UUID, ticket_id: UUID) -> None:
    await _case(ctx, case_id, "qa.manage")
    res = await ctx.db.execute(text("DELETE FROM test_case_links WHERE test_case_id = :c AND ticket_id = :t RETURNING 1"),
                               {"c": case_id, "t": ticket_id})
    if res.first() is None:
        raise NotFound()


@router.get("/tickets/{ref}/tests", summary="QA-02: test cases linked to an item, with latest result")
async def ticket_tests(ctx: Ctx, ref: str):
    t = await tickets.resolve(ctx, ref)
    ctx.principal.require("ticket.read_internal", org_id=t.organization_id, project_id=t.project_id, hide=True)
    rows = (await ctx.db.execute(text("""
        SELECT c.id, c.key, c.title, c.automation_ref,
               r.outcome::text AS last_outcome, r.executed_at AS last_executed_at, tr.name AS last_run
          FROM test_case_links l JOIN test_cases c ON c.id = l.test_case_id
          LEFT JOIN LATERAL (SELECT * FROM test_results x WHERE x.test_case_id = c.id
                              AND (x.ticket_id = :t OR x.ticket_id IS NULL)
                              ORDER BY x.executed_at DESC LIMIT 1) r ON true
          LEFT JOIN test_runs tr ON tr.id = r.run_id
         WHERE l.ticket_id = :t ORDER BY c.key"""), {"t": t.id})).mappings()
    return [dict(r) for r in rows]


# ------------------------------------------------------------------ builds --

@router.post("/projects/{project_id}/builds", status_code=status.HTTP_201_CREATED)
async def register_build(ctx: Ctx, project_id: UUID, body: BuildIn):
    p = ctx.principal
    if not (p.has("release.manage", project_id=project_id) or p.has("qa.execute", project_id=project_id)):
        p.require("release.manage", project_id=project_id)
    await _project(ctx, project_id, "ticket.read_internal")
    try:
        bid = (await ctx.db.execute(text("""INSERT INTO builds (project_id, version, git_sha, image_digest, ci_url)
                                            VALUES (:p, :v, :s, :d, :u) RETURNING id"""),
                                    {"p": project_id, "v": body.version, "s": body.git_sha, "d": body.image_digest,
                                     "u": body.ci_url})).scalar_one()
    except IntegrityError:
        raise Conflict("Build version already registered") from None
    return {"id": bid, **body.model_dump()}


@router.get("/projects/{project_id}/builds")
async def list_builds(ctx: Ctx, project_id: UUID):
    await _project(ctx, project_id, "ticket.read_internal")
    rows = (await ctx.db.execute(text("SELECT id, version, git_sha, image_digest, ci_url, created_at FROM builds "
                                      "WHERE project_id = :p ORDER BY created_at DESC LIMIT 100"),
                                 {"p": project_id})).mappings()
    return [dict(r) for r in rows]


# -------------------------------------------------------------------- runs --

async def _run(ctx: Ctx, run_id: UUID, perm: str, *, lock: bool = False) -> dict:
    sql = """
        SELECT r.id, r.project_id, r.name, r.status::text AS status, r.source::text AS source, r.environment_id,
               r.build_id, r.release_id, r.planned_case_ids, r.started_at, r.completed_at, r.executed_by,
               e.name AS environment, b.version AS build_version, b.git_sha
          FROM test_runs r LEFT JOIN environments e ON e.id = r.environment_id LEFT JOIN builds b ON b.id = r.build_id
         WHERE r.id = :r"""
    stmt = text(sql + (" FOR UPDATE OF r" if lock else ""))  # noqa: S608 — constant SQL + constant lock suffix
    row = (await ctx.db.execute(stmt, {"r": run_id})).mappings().first()
    if row is None:
        raise NotFound()
    await _project(ctx, row["project_id"], perm)
    return dict(row)


async def create_run(ctx: RequestContext, project_id: UUID, body: RunIn, *, source: str = "manual",
                     status_: str = "in_progress") -> UUID:
    return (await ctx.db.execute(text("""
        INSERT INTO test_runs (project_id, build_id, environment_id, release_id, name, source, executed_by, status,
                               planned_case_ids)
        VALUES (:p, :b, :e, :rel, :n, CAST(:src AS test_run_source), :by, CAST(:st AS test_run_status), :cases)
        RETURNING id"""),
        {"p": project_id, "b": body.build_id, "e": body.environment_id, "rel": body.release_id,
         "n": clean_text(body.name), "src": source, "by": ctx.principal.user_id, "st": status_,
         "cases": body.case_ids})).scalar_one()


@router.post("/projects/{project_id}/test-runs", status_code=status.HTTP_201_CREATED)
async def new_run(ctx: Ctx, project_id: UUID, body: RunIn):
    await _project(ctx, project_id, "qa.execute")
    rid = await create_run(ctx, project_id, body)
    return await get_run(ctx, rid)


@router.get("/projects/{project_id}/test-runs")
async def list_runs(ctx: Ctx, project_id: UUID):
    await _project(ctx, project_id, "ticket.read_internal")
    rows = (await ctx.db.execute(text("""
        SELECT r.id, r.name, r.status::text AS status, r.source::text AS source, r.started_at, r.completed_at,
               count(x.id) FILTER (WHERE x.outcome = 'passed') AS passed,
               count(x.id) FILTER (WHERE x.outcome = 'failed') AS failed,
               count(x.id) AS executed, cardinality(r.planned_case_ids) AS planned
          FROM test_runs r LEFT JOIN test_results x ON x.run_id = r.id
         WHERE r.project_id = :p GROUP BY r.id ORDER BY r.started_at DESC LIMIT 100"""), {"p": project_id})).mappings()
    return [dict(r) for r in rows]


@router.get("/test-runs/{run_id}")
async def get_run(ctx: Ctx, run_id: UUID):
    run = await _run(ctx, run_id, "ticket.read_internal")
    results = (await ctx.db.execute(text("""
        SELECT x.id, x.test_case_id, c.key AS case_key, c.title AS case_title, x.outcome::text AS outcome,
               x.ticket_id, t.key AS ticket_key, x.defect_ticket_id, d.key AS defect_key, x.evidence, x.log_excerpt,
               x.duration_ms, x.executed_at
          FROM test_results x JOIN test_cases c ON c.id = x.test_case_id
          LEFT JOIN tickets t ON t.id = x.ticket_id LEFT JOIN tickets d ON d.id = x.defect_ticket_id
         WHERE x.run_id = :r ORDER BY x.executed_at"""), {"r": run_id})).mappings().all()
    done = {r["test_case_id"] for r in results}
    pending = []
    if run["planned_case_ids"]:
        pending = [dict(r) for r in (await ctx.db.execute(text(
            "SELECT id, key, title FROM test_cases WHERE id = ANY(:ids) ORDER BY key"),
            {"ids": [c for c in run["planned_case_ids"] if c not in done]})).mappings()]
    return {**run, "results": [dict(r) for r in results], "pending_cases": pending}


async def _auto_defect(ctx: RequestContext, run: dict, case: dict, verified: Ticket | None, log: str,
                       evidence: str) -> Ticket:
    """QA-05: defect inherits component, environment and build from the execution context."""
    env_line = ", ".join(x for x in (f"Environment: {run['environment']}" if run.get("environment") else "",
                                      f"Build: {run['build_version']} ({run['git_sha'][:12]})" if run.get("build_version")
                                      else "") if x)
    steps = "\n".join(f"{i}. {s.get('action', '')} — expected: {s.get('expected', '')}"
                      for i, s in enumerate(case.get("steps") or [], 1))
    body = tsc.TicketCreateStaff(
        project_id=run["project_id"], type=WorkItemType.defect,
        title=f"[{case['key']}] failed: {case['title']}"[:255],
        description=f"Automatically created from test run '{run['name']}'.\n\nSteps:\n{steps or '-'}\n\n"
                    f"Expected: {case.get('expected_result') or '-'}\n\nEvidence:\n{evidence or '-'}\n\nLog:\n{log or '-'}",
        environment_details=env_line,
        component_id=verified.component_id if verified else None)
    d = await tickets.create(ctx, body, enforce_required_fields=False)
    if verified is not None:
        await ctx.db.execute(text("""INSERT INTO ticket_links (source_id, target_id, link_type, created_by)
                                     VALUES (:d, :v, 'derived_from', :u) ON CONFLICT DO NOTHING"""),
                             {"d": d.id, "v": verified.id, "u": ctx.principal.user_id})
    await ctx.db.execute(text("INSERT INTO test_case_links (test_case_id, ticket_id) VALUES (:c, :t) "
                              "ON CONFLICT DO NOTHING"), {"c": case["id"], "t": d.id})
    return d


async def record_result(ctx: RequestContext, run: dict, case: dict, *, outcome: str, verified: Ticket | None,
                        evidence: str = "", log: str = "", duration_ms: int | None = None,
                        create_defect: bool = False) -> dict:
    defect = None
    if outcome == "failed" and create_defect:
        defect = await _auto_defect(ctx, run, case, verified, log, evidence)
    rid = (await ctx.db.execute(text("""
        INSERT INTO test_results (run_id, test_case_id, test_case_version, ticket_id, outcome, evidence, log_excerpt,
                                  duration_ms, defect_ticket_id, executed_by)
        VALUES (:run, :case, :ver, :t, CAST(:o AS test_outcome), :ev, :log, :dur, :def, :by)
        ON CONFLICT (run_id, test_case_id) DO UPDATE SET outcome = EXCLUDED.outcome, evidence = EXCLUDED.evidence,
            log_excerpt = EXCLUDED.log_excerpt, duration_ms = EXCLUDED.duration_ms, ticket_id = EXCLUDED.ticket_id,
            defect_ticket_id = COALESCE(EXCLUDED.defect_ticket_id, test_results.defect_ticket_id),
            executed_by = EXCLUDED.executed_by, executed_at = clock_timestamp(),
            test_case_version = EXCLUDED.test_case_version
        RETURNING id"""),
        {"run": run["id"], "case": case["id"], "ver": case["version"], "t": verified.id if verified else None,
         "o": outcome, "ev": clean_text(evidence), "log": log[:20_000], "dur": duration_ms,
         "def": defect.id if defect else None, "by": ctx.principal.user_id})).scalar_one()
    return {"id": rid, "outcome": outcome, "defect_key": defect.key if defect else None}


@router.post("/test-runs/{run_id}/results", status_code=status.HTTP_201_CREATED)
async def add_result(ctx: Ctx, run_id: UUID, body: ResultIn):
    run = await _run(ctx, run_id, "qa.execute", lock=True)
    if run["status"] == "completed":
        raise Conflict("This run is completed")
    case = await _case(ctx, body.test_case_id, "qa.execute")
    if case["project_id"] != run["project_id"]:
        raise Unprocessable("Test case belongs to another project")
    verified = await tickets.resolve(ctx, body.ticket) if body.ticket else None
    if run["status"] == "planned":
        await ctx.db.execute(text("UPDATE test_runs SET status = 'in_progress' WHERE id = :r"), {"r": run_id})
    res = await record_result(ctx, run, case, outcome=body.outcome, verified=verified, evidence=body.evidence,
                              log=body.log_excerpt, duration_ms=body.duration_ms, create_defect=body.create_defect)
    await audit(ctx.db, actor_id=ctx.principal.user_id, actor_kind=ctx.principal.kind, action="qa.result",
                entity_type="test_run", entity_id=run_id, organization_id=verified.organization_id if verified else None,
                after={"case": case["key"], "outcome": body.outcome, "ticket": body.ticket,
                       "defect": res["defect_key"]}, ip=ctx.ip)
    if verified is not None:
        await emit(ctx.db, event_type="qa.result", aggregate_type="ticket", aggregate_id=verified.id,
                   organization_id=verified.organization_id, payload={"outcome": body.outcome, "case": case["key"]})
    return res


@router.post("/test-runs/{run_id}/complete")
async def complete_run(ctx: Ctx, run_id: UUID):
    await _run(ctx, run_id, "qa.execute", lock=True)
    await ctx.db.execute(text("UPDATE test_runs SET status = 'completed', completed_at = now() WHERE id = :r"),
                         {"r": run_id})
    return await get_run(ctx, run_id)


@router.post("/test-runs/{run_id}/import", summary="QA-04: ingest JUnit XML or Cucumber JSON")
async def import_results(ctx: Ctx, run_id: UUID, file: UploadFile, format: Literal["junit", "cucumber"] = "junit",  # noqa: A002
                         create_missing: bool = True, create_defects: bool = False):
    run = await _run(ctx, run_id, "qa.execute", lock=True)
    if run["status"] == "completed":
        raise Conflict("This run is completed")
    data = await file.read(MAX_REPORT + 1)
    if len(data) > MAX_REPORT:
        raise Unprocessable("Report exceeds 5 MB")
    try:
        parsed = parse_junit(data) if format == "junit" else parse_cucumber(data)
    except IngestError as e:
        raise Unprocessable(str(e)) from None
    if not parsed:
        raise Unprocessable("No test cases found in the report")
    summary = {"total": len(parsed), "matched": 0, "created": 0, "unmatched": [], "passed": 0, "failed": 0,
               "skipped": 0, "defects": []}
    for r in parsed:
        row = (await ctx.db.execute(text("SELECT id FROM test_cases WHERE project_id = :p AND automation_ref = :ref"),
                                    {"p": run["project_id"], "ref": r.ref})).scalar_one_or_none()
        if row is None:
            if not create_missing:
                summary["unmatched"].append(r.ref)
                continue
            row = (await _insert_case(ctx, run["project_id"], CaseIn(title=r.title or r.ref, automation_ref=r.ref)))["id"]
            summary["created"] += 1
        else:
            summary["matched"] += 1
        case = await _case(ctx, row, "qa.execute")
        res = await record_result(ctx, run, case, outcome=r.outcome, verified=None, log=r.log,
                                  duration_ms=r.duration_ms, create_defect=create_defects and r.outcome == "failed")
        summary[r.outcome] = summary.get(r.outcome, 0) + 1
        if res["defect_key"]:
            summary["defects"].append(res["defect_key"])
    await ctx.db.execute(text("UPDATE test_runs SET source = CAST(:s AS test_run_source), status = 'in_progress' "
                              "WHERE id = :r"), {"s": format, "r": run_id})
    await audit(ctx.db, actor_id=ctx.principal.user_id, actor_kind=ctx.principal.kind, action="qa.import",
                entity_type="test_run", entity_id=run_id, organization_id=None,
                after={k: v for k, v in summary.items() if k != "unmatched"}, ip=ctx.ip)
    return summary

