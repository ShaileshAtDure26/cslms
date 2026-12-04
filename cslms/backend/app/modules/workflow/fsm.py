"""Deterministic work-item state machine (spec §4, WF-01..08).

``TRANSITIONS`` is the transition matrix: (from, to) -> rule. Anything not in
the table is rejected (SEC-T10). Each rule names the roles allowed to perform
it (scoped to the ticket's org/project) and the guards that must hold.
Guards read the full CSLMS schema, so cross-module gates (CCB approval, PR
link, QA evidence, SoD) are enforced from Phase 1 even before those modules'
UIs exist.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Status as S
from app.models import Ticket

SUPPORT = frozenset({"support_agent", "support_manager"})
ARCH = frozenset({"solution_architect"})
CCB = frozenset({"ccb_approver", "engineering_director"})
DEV = frozenset({"software_engineer", "engineering_lead"})
QA = frozenset({"qa_engineer"})
REL = frozenset({"release_manager"})
REOPENERS = frozenset({"customer_manager", "support_manager"})

RISK_CCB_THRESHOLD = 50  # REQ-05


@dataclass
class TransitionInput:
    reason: str | None = None
    fields: dict[str, Any] = field(default_factory=dict)  # validated by the API schema


@dataclass
class GuardContext:
    db: AsyncSession
    ticket: Ticket
    to: S
    data: TransitionInput
    actor_id: Any
    reopen_grace_days: int


Guard = Callable[[GuardContext], Awaitable[str | None]]  # returns failure message or None


# ---------------------------------------------------------------- guards ---

async def g_reason(c: GuardContext) -> str | None:
    return None if c.data.reason and c.data.reason.strip() else "A reason is required for this transition"


async def g_canonical(c: GuardContext) -> str | None:
    cid = c.data.fields.get("canonical_ticket_id")
    if not cid:
        return "canonical_ticket_id is required to mark a duplicate"
    if cid == c.ticket.id:
        return "A ticket cannot duplicate itself"
    row = (await c.db.execute(text(
        "SELECT organization_id, status::text AS status FROM tickets WHERE id = :id"), {"id": cid})).mappings().first()
    if row is None or row["organization_id"] != c.ticket.organization_id:
        return "Canonical ticket not found in the same organization"
    if row["status"] == "duplicate":
        return "Canonical ticket is itself a duplicate; link to its canonical item"
    return None


async def g_severity_priority(c: GuardContext) -> str | None:
    sev = c.data.fields.get("severity") or c.ticket.severity
    pri = c.data.fields.get("priority") or c.ticket.priority
    return None if sev and pri else "Severity and Priority must be set before triage (TRI-02)"


async def _risk(c: GuardContext) -> tuple[int, bool]:
    row = (await c.db.execute(text("""
        SELECT GREATEST(t.arch_risk_score, COALESCE(r.risk_score, 0)) AS score,
               t.is_breaking_change OR COALESCE(r.api_breaking_change, false) AS breaking
          FROM tickets t LEFT JOIN requirement_specs r ON r.ticket_id = t.id WHERE t.id = :id"""),
        {"id": c.ticket.id})).mappings().one()
    return int(row["score"]), bool(row["breaking"])


async def g_not_major(c: GuardContext) -> str | None:
    score, breaking = await _risk(c)
    if breaking or score > RISK_CCB_THRESHOLD:
        return f"Risk score {score}{' / breaking change' if breaking else ''} requires CCB review (REQ-05)"
    return None


async def g_analysis_complete(c: GuardContext) -> str | None:
    row = (await c.db.execute(text("""
        SELECT r.is_complete AS complete,
               (SELECT count(*) FROM effort_estimates e WHERE e.ticket_id = r.ticket_id) AS estimates
          FROM requirement_specs r WHERE r.ticket_id = :id"""), {"id": c.ticket.id})).mappings().first()
    if row is None or not row["complete"]:
        return "Technical specification and risk assessment must be completed (REQ-01, REQ-04)"
    if row["estimates"] == 0:
        return "Effort estimates must be recorded (REQ-02)"
    return None


async def g_ccb_approved(c: GuardContext) -> str | None:
    row = (await c.db.execute(text("""
        SELECT status::text AS status FROM ccb_reviews WHERE ticket_id = :id
         ORDER BY opened_at DESC LIMIT 1"""), {"id": c.ticket.id})).mappings().first()
    if row is None or row["status"] not in ("approved", "conditionally_approved"):
        return "An approved CCB decision is required (CCB-02)"
    return None


async def g_assignee(c: GuardContext) -> str | None:
    aid = c.data.fields.get("assignee_id") or c.ticket.assignee_id
    if not aid:
        return "An assignee is required"
    row = (await c.db.execute(text(
        "SELECT kind::text AS kind, status::text AS status FROM users WHERE id = :id"), {"id": aid})).mappings().first()
    if row is None or row["kind"] != "staff" or row["status"] != "active":
        return "Assignee must be an active staff user in scope"
    return None


async def g_block_reason(c: GuardContext) -> str | None:
    if not c.data.fields.get("blocked_reason_code"):
        return "blocked_reason_code is required (pauses SLA clock)"
    return await g_reason(c)


async def g_resolution(c: GuardContext) -> str | None:
    missing = [f for f in ("fix_version", "resolution_code")
               if not (c.data.fields.get(f) or getattr(c.ticket, f))]
    if missing:
        return f"Required to resolve: {', '.join(missing)}"
    n = (await c.db.execute(text(
        "SELECT count(*) FROM scm_links WHERE ticket_id = :id AND kind = 'pull_request'"),
        {"id": c.ticket.id})).scalar_one()
    return None if n else "A linked Git pull request is required to resolve (DEV-05)"


async def g_target_env(c: GuardContext) -> str | None:
    env = c.data.fields.get("target_environment_id") or c.ticket.target_environment_id
    return None if env else "Target QA environment must be specified"


async def g_separation_of_duties(c: GuardContext) -> str | None:
    if c.ticket.assignee_id and c.ticket.assignee_id == c.actor_id:
        return "Separation of duties: the assigned developer cannot verify their own work (WF-06, QA-07)"
    return None


async def g_passing_test(c: GuardContext) -> str | None:
    # Evidence = results recorded against this item, plus automated results of test cases linked to it (QA-02/04).
    row = (await c.db.execute(text("""
        SELECT tr.outcome::text AS outcome, tr.executed_by
          FROM test_results tr
         WHERE tr.ticket_id = :id
            OR (tr.ticket_id IS NULL AND tr.test_case_id IN (SELECT test_case_id FROM test_case_links
                                                             WHERE ticket_id = :id))
         ORDER BY tr.executed_at DESC LIMIT 1"""), {"id": c.ticket.id})).mappings().first()
    if row is None or row["outcome"] != "passed":
        return "The latest linked test execution must be passing (QA-06)"
    if row["executed_by"] is not None and row["executed_by"] == c.ticket.assignee_id:
        return "Verification evidence must be produced by someone other than the developer (WF-06)"
    return None


async def g_in_release(c: GuardContext) -> str | None:
    n = (await c.db.execute(text("SELECT count(*) FROM release_items WHERE ticket_id = :id"),
                            {"id": c.ticket.id})).scalar_one()
    return None if n or c.ticket.fix_release_id else "Item must be part of a release manifest (REL-01)"


async def g_reopen_window(c: GuardContext) -> str | None:
    from datetime import UTC, datetime, timedelta
    closed = c.ticket.closed_at or c.ticket.updated_at
    if closed and datetime.now(UTC) - closed > timedelta(days=c.reopen_grace_days):
        return f"Reopen window of {c.reopen_grace_days} days has expired (WF-05)"
    return await g_reason(c)


# ------------------------------------------------------------ the matrix ---

@dataclass(frozen=True)
class Rule:
    roles: frozenset[str]
    guards: tuple[Guard, ...] = ()
    customer_visible_reason: bool = False   # reason is shown to the customer


def _r(roles: frozenset[str] | set[str], *guards: Guard, public: bool = False) -> Rule:
    return Rule(frozenset(roles), tuple(guards), public)


TRANSITIONS: dict[tuple[S, S], Rule] = {
    # New
    (S.new, S.triaged): _r(SUPPORT, g_severity_priority),
    (S.new, S.waiting_for_reporter): _r(SUPPORT, g_reason, public=True),
    (S.new, S.duplicate): _r(SUPPORT, g_canonical),
    (S.new, S.rejected): _r(SUPPORT, g_reason, public=True),
    # Triaged
    (S.triaged, S.in_analysis): _r(SUPPORT | ARCH),
    (S.triaged, S.assigned): _r(SUPPORT | {"engineering_lead"}, g_not_major, g_assignee),
    (S.triaged, S.waiting_for_reporter): _r(SUPPORT, g_reason, public=True),
    (S.triaged, S.duplicate): _r(SUPPORT, g_canonical),
    (S.triaged, S.rejected): _r(SUPPORT, g_reason, public=True),
    # In Analysis
    (S.in_analysis, S.pending_ccb): _r(ARCH, g_analysis_complete),
    (S.in_analysis, S.assigned): _r(ARCH, g_analysis_complete, g_not_major, g_assignee),
    (S.in_analysis, S.rejected): _r(ARCH, g_reason, public=True),
    # Pending CCB
    (S.pending_ccb, S.assigned): _r(CCB, g_ccb_approved, g_assignee),
    (S.pending_ccb, S.in_analysis): _r(CCB, g_reason),
    (S.pending_ccb, S.rejected): _r(CCB, g_reason, public=True),
    # Assigned
    (S.assigned, S.in_progress): _r(DEV),
    (S.assigned, S.triaged): _r(DEV | SUPPORT, g_reason),
    (S.assigned, S.waiting_for_reporter): _r(DEV | SUPPORT, g_reason, public=True),
    # In Progress
    (S.in_progress, S.resolved): _r(DEV, g_resolution),
    (S.in_progress, S.blocked): _r(DEV, g_block_reason),
    (S.in_progress, S.waiting_for_reporter): _r(DEV | SUPPORT, g_reason, public=True),
    # Blocked / Waiting (SLA resumes on exit)
    (S.blocked, S.in_progress): _r(DEV | SUPPORT, g_reason),
    (S.blocked, S.assigned): _r(DEV | SUPPORT, g_reason),
    (S.blocked, S.triaged): _r(DEV | SUPPORT, g_reason),
    (S.waiting_for_reporter, S.in_progress): _r(DEV | SUPPORT),
    (S.waiting_for_reporter, S.assigned): _r(DEV | SUPPORT),
    (S.waiting_for_reporter, S.triaged): _r(DEV | SUPPORT),
    # Resolved
    (S.resolved, S.in_verification): _r(DEV | QA, g_target_env),
    (S.resolved, S.reopened): _r(DEV | QA, g_reason),
    # In Verification
    (S.in_verification, S.verified): _r(QA, g_separation_of_duties, g_passing_test),
    (S.in_verification, S.reopened): _r(QA, g_reason),
    # Verified
    (S.verified, S.released): _r(REL, g_in_release),
    (S.verified, S.closed): _r(REL),
    (S.verified, S.reopened): _r(REL | QA, g_reason),
    # Released -> Closed (customer confirmation, PORT-05, or release manager)
    (S.released, S.closed): _r(REL | REOPENERS),
    (S.released, S.reopened): _r(REOPENERS, g_reopen_window),
    # Closed / Rejected
    (S.closed, S.reopened): _r(REOPENERS, g_reopen_window),
    (S.rejected, S.reopened): _r(REOPENERS, g_reopen_window),
    # Reopened -> back into work (F-10)
    (S.reopened, S.triaged): _r(SUPPORT),
    (S.reopened, S.assigned): _r(SUPPORT | {"engineering_lead"}, g_assignee),
    (S.reopened, S.in_progress): _r(DEV),
}

# SLA behaviour per state (consumed by the SLA engine, Phase 2).
SLA_PAUSED_STATES = frozenset({S.blocked, S.waiting_for_reporter})
SLA_STOP_STATES = frozenset({S.resolved, S.closed, S.released, S.rejected, S.duplicate})

# Customer-safe lifecycle stage labels (PORT-04).
CUSTOMER_STAGE: dict[S, str] = {
    S.new: "Submitted",
    S.triaged: "Under Review", S.in_analysis: "Under Review", S.pending_ccb: "Under Review",
    S.waiting_for_reporter: "Awaiting Your Response",
    S.assigned: "Scheduled",
    S.in_progress: "In Progress", S.blocked: "In Progress", S.reopened: "Reopened",
    S.resolved: "In Testing", S.in_verification: "In Testing", S.verified: "In Testing",
    S.released: "Released", S.closed: "Closed", S.rejected: "Declined", S.duplicate: "Duplicate",
}


def allowed_targets(current: S) -> list[S]:
    return [to for (frm, to) in TRANSITIONS if frm == current]
