"""Phase 7.2 — project workflow rules: an overlay that can only make the fixed lifecycle STRICTER.

What a project may do (stored as a versioned JSON document per project):
* rename statuses for staff (customers keep the fixed, customer-safe stage names, PORT-04);
* per transition: disable it, narrow the roles allowed (subset of the base roles), require a reason,
  require custom fields to be filled;
* per status: require custom fields to be filled on entering it.

What it can never do: add transitions, widen roles, or remove the base guards in ``fsm.py`` (CCB approval,
linked PR, passing QA evidence, separation of duties, release manifest, reopen window). Validation also
keeps every status able to reach an end state and keeps the customer's reopen / confirm rights.
System automation (SCM and deployment webhooks, reporter-reply resume) is evaluated against the base rules.
"""

from __future__ import annotations

import json
import time
import uuid
from typing import Any

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import text

from app.core.audit import audit
from app.core.db import elevated
from app.core.errors import Conflict, Forbidden, InvalidTransition, NotFound, Unprocessable
from app.core.principal import Ctx, RequestContext
from app.core.sanitize import clean_text
from app.models import Status as S
from app.models import Ticket
from app.modules.workflow import fsm

router = APIRouter(prefix="/api/v1", tags=["configuration"])

START = (S.new, S.triaged)                        # customer items start in New, internal items in Triaged
END = frozenset({S.closed, S.rejected, S.duplicate})
# Customer rights (PORT-05 confirm, WF-05 reopen) and the way back into work after a reopen.
PROTECTED = frozenset({(S.released, S.closed), (S.released, S.reopened), (S.closed, S.reopened),
                       (S.rejected, S.reopened)})

GUARD_LABELS = {
    "g_reason": "Reason required", "g_canonical": "Canonical item required",
    "g_severity_priority": "Severity and priority set", "g_not_major": "Risk below CCB threshold",
    "g_analysis_complete": "Analysis and estimates complete", "g_ccb_approved": "CCB approval",
    "g_assignee": "Active staff assignee", "g_block_reason": "Block reason code",
    "g_resolution": "Fix version, resolution and linked pull request", "g_target_env": "Target QA environment",
    "g_separation_of_duties": "Separation of duties", "g_passing_test": "Passing test evidence by someone else",
    "g_in_release": "In a release manifest", "g_reopen_window": "Within the reopen window",
}


_REASON_GUARDS = {"g_reason", "g_block_reason", "g_reopen_window"}   # base guards that already demand a reason


def tkey(frm: S, to: S) -> str:
    return f"{frm.value}>{to.value}"


class TransitionRule(BaseModel):
    model_config = ConfigDict(extra="forbid")
    disabled: bool = False
    roles: list[str] | None = Field(default=None, max_length=20)   # None = base roles
    require_reason: bool = False
    require_fields: list[str] = Field(default_factory=list, max_length=20)


class StatusRule(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    label: str | None = Field(default=None, max_length=40)
    require_fields: list[str] = Field(default_factory=list, max_length=20)

    @field_validator("label")
    @classmethod
    def _l(cls, v: str | None) -> str | None:
        return (clean_text(v).strip() or None) if v is not None else None


class Rules(BaseModel):
    model_config = ConfigDict(extra="forbid")
    statuses: dict[S, StatusRule] = Field(default_factory=dict)
    transitions: dict[str, TransitionRule] = Field(default_factory=dict, max_length=100)

    def compact(self) -> dict[str, Any]:
        """Drop no-op entries so the stored document and its history stay readable."""
        st = {k.value: v.model_dump(exclude_defaults=True) for k, v in self.statuses.items()}
        tr = {k: v.model_dump(exclude_defaults=True) for k, v in self.transitions.items()}
        return {"statuses": {k: v for k, v in st.items() if v}, "transitions": {k: v for k, v in tr.items() if v}}


class RulesIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    rules: Rules
    note: str = Field(default="", max_length=300)
    base_version: int | None = None                 # optimistic lock against concurrent editors


def _parse_key(k: str) -> tuple[S, S] | None:
    try:
        a, b = k.split(">")
        return S(a), S(b)
    except ValueError:
        return None


def _enabled_edges(rules: Rules) -> set[tuple[S, S]]:
    off = {_parse_key(k) for k, r in rules.transitions.items() if r.disabled}
    return {e for e in fsm.TRANSITIONS if e not in off}


def problems(rules: Rules, field_keys: set[str]) -> list[str]:
    out: list[str] = []
    for k, r in rules.transitions.items():
        e = _parse_key(k)
        if e is None or e not in fsm.TRANSITIONS:
            out.append(f"{k}: not a transition of the lifecycle (project rules cannot add transitions)")
            continue
        base = fsm.TRANSITIONS[e].roles
        if e in PROTECTED and (r.disabled or r.roles is not None):
            out.append(f"{k}: protected (customer confirm/reopen rights) — it cannot be disabled or narrowed")
        if r.roles is not None:
            if not r.roles:
                out.append(f"{k}: at least one role must remain")
            extra = sorted(set(r.roles) - base)
            if extra:
                out.append(f"{k}: roles {', '.join(extra)} are not allowed by the base lifecycle (rules can only narrow)")
        for f in r.require_fields:
            if f not in field_keys:
                out.append(f"{k}: unknown or archived field '{f}'")
    for st, r in rules.statuses.items():
        if r.require_fields and st == S.new:
            out.append("new: use 'required on create' on the field instead")
        for f in r.require_fields:
            if f not in field_keys:
                out.append(f"{st.value}: unknown or archived field '{f}'")
    # Every status that can still be reached must still be able to reach an end state.
    edges = _enabled_edges(rules)
    succ: dict[S, set[S]] = {}
    for a, b in edges:
        succ.setdefault(a, set()).add(b)
    reach, todo = set(START), list(START)
    while todo:
        for n in succ.get(todo.pop(), ()):
            if n not in reach:
                reach.add(n)
                todo.append(n)
    can_end = set(END)
    changed = True
    while changed:
        changed = False
        for a, b in edges:
            if b in can_end and a not in can_end:
                can_end.add(a)
                changed = True
    stuck = sorted(s.value for s in reach - can_end)
    if stuck:
        out.append(f"Items in {', '.join(stuck)} could never be finished with these transitions disabled")
    return out


# ------------------------------------------------------------------ storage

_cache: dict[uuid.UUID, tuple[float, Rules, int]] = {}
_TTL = 5.0


async def load(db: Any, project_id: uuid.UUID, *, cached: bool = False) -> tuple[Rules, int]:
    """Current rules (empty = base lifecycle) and version. Enforcement reads uncached; display may use the
    short cache so lists stay cheap."""
    hit = _cache.get(project_id)
    if cached and hit and time.monotonic() - hit[0] < _TTL:
        return hit[1], hit[2]
    async with elevated(db):
        row = (await db.execute(text("SELECT version, rules FROM workflow_schemes WHERE project_id = :p"),
                                {"p": project_id})).first()
    if row is None:
        rules, ver = Rules(), 0
    else:
        raw = row[1] if isinstance(row[1], dict) else json.loads(row[1])
        rules, ver = Rules.model_validate(raw), row[0]
    _cache[project_id] = (time.monotonic(), rules, ver)
    return rules, ver


async def fields_required_by_rules(db: Any, project_id: uuid.UUID) -> set[str]:
    rules, _ = await load(db, project_id)
    keys = {f for r in rules.transitions.values() for f in r.require_fields}
    return keys | {f for r in rules.statuses.values() for f in r.require_fields}


def labels(rules: Rules) -> dict[str, str]:
    return {k.value: v.label for k, v in rules.statuses.items() if v.label}


def allowed_for(rules: Rules, frm: S, roles: set[str] | frozenset[str]) -> list[S]:
    out = []
    for to in fsm.allowed_targets(frm):
        r = rules.transitions.get(tkey(frm, to))
        if r and r.disabled:
            continue
        allowed = set(r.roles) if r and r.roles is not None else fsm.TRANSITIONS[(frm, to)].roles
        if allowed & roles:
            out.append(to)
    return out


# ------------------------------------------------------------------ enforcement

async def enforce(ctx: RequestContext, t: Ticket, frm: S, to: S, reason: str | None,
                  roles: set[str] | frozenset[str]) -> list[str]:
    """Raise for disabled / role-narrowed transitions; return extra guard failures (reason, fields)."""
    rules, ver = await load(ctx.db, t.project_id)
    if ver == 0:
        return []
    r = rules.transitions.get(tkey(frm, to))
    if r and r.disabled:
        raise InvalidTransition(f"Transition {frm.value} -> {to.value} is disabled in this project's workflow",
                                errors=[{"allowed": [s.value for s in allowed_for(rules, frm, roles)]}])
    if r and r.roles is not None and not (set(r.roles) & roles):
        raise Forbidden(f"This project restricts {frm.value} -> {to.value} to: {', '.join(sorted(r.roles))}")
    failures = []
    base_asks_reason = any(g.__name__ in _REASON_GUARDS for g in fsm.TRANSITIONS[(frm, to)].guards)
    if r and r.require_reason and not base_asks_reason and not (reason and reason.strip()):
        failures.append("This project requires a reason for this transition")
    keys = list(dict.fromkeys((r.require_fields if r else []) + (rules.statuses.get(to, StatusRule()).require_fields)))
    if keys:
        from app.modules.config.fields import missing_fields
        missing = await missing_fields(ctx.db, t, keys)
        if missing:
            failures.append(f"Fill in before this step: {', '.join(missing)}")
    return failures


# ------------------------------------------------------------------ API

def _staff_project(ctx: RequestContext, project_id: uuid.UUID, *, manage: bool) -> None:
    if not ctx.principal.is_staff:
        raise NotFound()
    ctx.principal.require("project.manage" if manage else "project.read", project_id=project_id)


async def _field_keys(ctx: RequestContext, project_id: uuid.UUID) -> set[str]:
    rows = (await ctx.db.execute(text("SELECT key FROM custom_field_defs WHERE project_id = :p AND is_active"),
                                 {"p": project_id})).scalars().all()
    return set(rows)


def _base() -> list[dict[str, Any]]:
    return [{"key": tkey(a, b), "from": a.value, "to": b.value, "roles": sorted(r.roles),
             "guards": [GUARD_LABELS.get(g.__name__, g.__name__) for g in r.guards],
             "protected": (a, b) in PROTECTED} for (a, b), r in fsm.TRANSITIONS.items()]


@router.get("/projects/{project_id}/workflow")
async def get_workflow(ctx: Ctx, project_id: uuid.UUID):
    _staff_project(ctx, project_id, manage=False)
    rules, ver = await load(ctx.db, project_id)
    return {"version": ver, "rules": rules.compact(), "base": _base(), "statuses": [s.value for s in S],
            "labels": labels(rules)}


@router.post("/projects/{project_id}/workflow/validate")
async def validate_workflow(ctx: Ctx, project_id: uuid.UUID, body: RulesIn):
    _staff_project(ctx, project_id, manage=True)
    return {"problems": problems(body.rules, await _field_keys(ctx, project_id))}


@router.put("/projects/{project_id}/workflow")
async def put_workflow(ctx: Ctx, project_id: uuid.UUID, body: RulesIn):
    _staff_project(ctx, project_id, manage=True)
    if not (await ctx.db.execute(text("SELECT 1 FROM projects WHERE id = :p"), {"p": project_id})).first():
        raise NotFound()
    found = problems(body.rules, await _field_keys(ctx, project_id))
    if found:
        raise Unprocessable("The workflow rules are not valid", errors=[{"problem": p} for p in found])
    cur = (await ctx.db.execute(text("SELECT version, rules FROM workflow_schemes WHERE project_id = :p FOR UPDATE"),
                                {"p": project_id})).first()
    ver = cur[0] if cur else 0
    if body.base_version is not None and body.base_version != ver:
        raise Conflict("Someone else changed this workflow; reload and apply your changes again")
    old = (cur[1] if isinstance(cur[1], dict) else json.loads(cur[1])) if cur else {"statuses": {}, "transitions": {}}
    new = body.rules.compact()
    if new == old:
        return {"version": ver, "rules": new, "labels": labels(body.rules)}
    nv = ver + 1
    params = {"p": project_id, "v": nv, "r": json.dumps(new), "u": ctx.principal.user_id}
    await ctx.db.execute(text("""
        INSERT INTO workflow_schemes (project_id, version, rules, updated_by) VALUES (:p, :v, CAST(:r AS JSONB), :u)
        ON CONFLICT (project_id) DO UPDATE SET version = EXCLUDED.version, rules = EXCLUDED.rules,
               updated_by = EXCLUDED.updated_by, updated_at = clock_timestamp()"""), params)
    await ctx.db.execute(text("""
        INSERT INTO workflow_scheme_versions (project_id, version, rules, note, changed_by)
        VALUES (:p, :v, CAST(:r AS JSONB), :n, :u)"""), {**params, "n": clean_text(body.note)})
    await audit(ctx.db, actor_id=ctx.principal.user_id, actor_kind="staff", action="workflow.update",
                entity_type="project", entity_id=project_id, organization_id=None,
                before={"version": ver, **old}, after={"version": nv, "note": body.note, **new}, ip=ctx.ip)
    _cache.pop(project_id, None)
    return {"version": nv, "rules": new, "labels": labels(body.rules)}


@router.get("/projects/{project_id}/workflow/history")
async def workflow_history(ctx: Ctx, project_id: uuid.UUID):
    _staff_project(ctx, project_id, manage=False)
    rows = (await ctx.db.execute(text("""
        SELECT v.version, v.rules, v.note, v.changed_at, u.display_name AS changed_by
          FROM workflow_scheme_versions v LEFT JOIN users u ON u.id = v.changed_by
         WHERE v.project_id = :p ORDER BY v.version DESC LIMIT 50"""), {"p": project_id})).mappings().all()
    return [{**dict(r), "rules": r["rules"] if isinstance(r["rules"], dict) else json.loads(r["rules"])} for r in rows]
