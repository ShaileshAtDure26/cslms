"""Change Control Board engine (CCB-01..06).

* A review is opened automatically when an item enters ``pending_ccb`` and
  withdrawn if it leaves that state without a decision.
* Votes are immutable rows (trigger + revoked privileges). Non-approve votes
  require a comment (DB CHECK + API).
* Decision rules:
    simple_majority  approve-side (approve + conditional) >= floor(N/2)+1 -> approved
                     reject >= floor(N/2)+1                              -> rejected
    unanimous        any reject -> rejected; approve-side == N            -> approved
  Any conditional vote on the winning side => ``conditionally_approved`` and
  the conditions are recorded on the review.
* CCB-03: the decisive approving vote is refused while the scheduled
  deployment overlaps a freeze window for the target environment (or all).
* CCB-05: emergency fast-track = approvals from a System Administrator AND an
  Engineering Director (two different people). Bypasses threshold and freeze,
  always audited and flagged ``is_emergency``.
"""

from __future__ import annotations

import datetime as dt
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import audit, emit
from app.core.config import get_settings
from app.core.errors import Conflict, Unprocessable
from app.models import Ticket

EMERGENCY_ROLES = ("system_admin", "engineering_director")


async def ensure_review(db: AsyncSession, ticket: Ticket, opened_by: UUID) -> UUID:
    rid = (await db.execute(text("SELECT id FROM ccb_reviews WHERE ticket_id = :t AND status = 'open'"),
                            {"t": ticket.id})).scalar_one_or_none()
    if rid:
        return rid
    spec = (await db.execute(text("SELECT deployment_window_start, risk_score FROM requirement_specs "
                                  "WHERE ticket_id = :t"), {"t": ticket.id})).mappings().first()
    rid = (await db.execute(text("""
        INSERT INTO ccb_reviews (ticket_id, threshold, required_voters, scheduled_deploy_at, opened_by)
        VALUES (:t, CAST(:th AS ccb_threshold), :n, :at, :by) RETURNING id"""),
        {"t": ticket.id, "th": get_settings().ccb_default_threshold, "n": get_settings().ccb_required_voters,
         "at": spec["deployment_window_start"] if spec else None, "by": opened_by})).scalar_one()
    await emit(db, event_type="ccb.review_opened", aggregate_type="ticket", aggregate_id=ticket.id,
               organization_id=ticket.organization_id, payload={"review_id": str(rid)})
    return rid


async def withdraw_open(db: AsyncSession, ticket: Ticket) -> None:
    await db.execute(text("UPDATE ccb_reviews SET status = 'withdrawn', decided_at = now() "
                          "WHERE ticket_id = :t AND status = 'open'"), {"t": ticket.id})


async def freeze_conflict(db: AsyncSession, at: dt.datetime | None, duration: dt.timedelta | None,
                          env: UUID | None) -> str | None:
    """Does the deployment [at, at + duration) overlap a freeze window? (duration defaults to 1 h)"""
    if at is None:
        return None
    end = at + (duration if duration and duration > dt.timedelta(0) else dt.timedelta(hours=1))
    row = (await db.execute(text("""
        SELECT name, starts_at, ends_at FROM freeze_windows
         WHERE tstzrange(starts_at, ends_at) && tstzrange(:s, :e)
           AND (environment_id IS NULL OR environment_id = :env)
         ORDER BY starts_at LIMIT 1"""), {"s": at, "e": end, "env": env})).mappings().first()
    if row is None:
        return None
    return f"Deployment window overlaps freeze '{row['name']}' ({row['starts_at']:%Y-%m-%d} – {row['ends_at']:%Y-%m-%d})"


def decide(threshold: str, required: int, votes: list[dict[str, Any]]) -> str | None:
    """Pure decision function. Returns new status or None if still open."""
    regular = [v for v in votes if not v.get("emergency")]
    yes = sum(1 for v in regular if v["decision"] in ("approve", "conditional"))
    no = sum(1 for v in regular if v["decision"] == "reject")
    conditional = any(v["decision"] == "conditional" for v in regular)
    approved = "conditionally_approved" if conditional else "approved"
    if threshold == "unanimous":
        if no:
            return "rejected"
        return approved if yes >= required else None
    need = required // 2 + 1
    if yes >= need:
        return approved
    if no >= need:
        return "rejected"
    return None


async def load_review(db: AsyncSession, review_id: UUID, *, lock: bool = False) -> dict[str, Any] | None:
    sql = """
        SELECT r.id, r.ticket_id, r.status::text AS status, r.threshold::text AS threshold, r.required_voters,
               r.is_emergency, r.target_environment_id, r.scheduled_deploy_at, r.conditions, r.opened_at,
               r.decided_at, s.deployment_window_end - s.deployment_window_start AS window_duration
          FROM ccb_reviews r LEFT JOIN requirement_specs s ON s.ticket_id = r.ticket_id
         WHERE r.id = :id"""
    lock_sql = " FOR UPDATE OF r" if lock else ""
    stmt = text(sql + lock_sql)  # noqa: S608 — constant SQL + constant lock suffix; values are bound
    row = (await db.execute(stmt, {"id": review_id})).mappings().first()
    return dict(row) if row else None


async def votes_of(db: AsyncSession, review_id: UUID) -> list[dict[str, Any]]:
    rows = (await db.execute(text("""
        SELECT v.id, v.voter_id, u.display_name AS voter_name, v.voter_role, v.decision::text AS decision,
               v.comment, v.conditions, v.created_at
          FROM ccb_votes v JOIN users u ON u.id = v.voter_id WHERE v.review_id = :r ORDER BY v.created_at"""),
        {"r": review_id})).mappings().all()
    out = []
    for r in rows:
        d = dict(r)
        d["emergency"] = d["voter_role"].startswith("emergency:")
        out.append(d)
    return out


async def cast_vote(db: AsyncSession, *, review: dict[str, Any], ticket: Ticket, voter_id: UUID, voter_role: str,
                    decision: str, comment: str, conditions: str, ip: str | None, actor_kind: str) -> dict[str, Any]:
    if review["status"] != "open":
        raise Conflict("This review is already decided")
    if decision != "approve" and not comment.strip():
        raise Unprocessable("A comment is mandatory for reject and conditional votes (CCB-02)")
    if decision == "conditional" and not conditions.strip():
        raise Unprocessable("Conditional approval must state its conditions")
    existing = await votes_of(db, review["id"])
    if any(v["voter_id"] == voter_id and not v["emergency"] for v in existing):
        raise Conflict("You have already voted on this review")
    projected = [*existing, {"decision": decision, "emergency": False}]
    outcome = decide(review["threshold"], review["required_voters"], projected)
    if outcome in ("approved", "conditionally_approved"):
        clash = await freeze_conflict(db, review["scheduled_deploy_at"], review["window_duration"],
                                      review["target_environment_id"])
        if clash:
            raise Conflict(f"{clash}. Reschedule the deployment before approving (CCB-03).")
    await db.execute(text("""
        INSERT INTO ccb_votes (review_id, voter_id, voter_role, decision, comment, conditions)
        VALUES (:r, :v, :role, CAST(:d AS ccb_decision), :c, :cond)"""),
        {"r": review["id"], "v": voter_id, "role": voter_role, "d": decision, "c": comment, "cond": conditions})
    await audit(db, actor_id=voter_id, actor_kind=actor_kind, action="ccb.vote", entity_type="ccb_review",
                entity_id=review["id"], organization_id=ticket.organization_id,
                after={"decision": decision, "comment": comment, "conditions": conditions, "role": voter_role},
                ip=ip)
    if outcome:
        all_conditions = "\n".join(v["conditions"] for v in projected[:-1] if v.get("conditions")) + \
                         (("\n" if conditions and len(projected) > 1 else "") + conditions if conditions else "")
        await _finalise(db, review, ticket, outcome, all_conditions.strip(), emergency=False, actor_id=voter_id,
                        ip=ip)
    return {"decision_recorded": decision, "review_status": outcome or "open"}


async def emergency_signoff(db: AsyncSession, *, review: dict[str, Any], ticket: Ticket, signer_id: UUID,
                            signer_role: str, justification: str, ip: str | None) -> dict[str, Any]:
    if review["status"] != "open":
        raise Conflict("This review is already decided")
    if signer_role not in EMERGENCY_ROLES:
        raise Unprocessable("Emergency sign-off requires the System Administrator or Engineering Director role")
    if len(justification.strip()) < 10:
        raise Unprocessable("An emergency justification is required")
    existing = [v for v in await votes_of(db, review["id"]) if v["emergency"]]
    if any(v["voter_id"] == signer_id for v in existing):
        raise Conflict("You have already signed this emergency change")
    if any(v["voter_role"] == f"emergency:{signer_role}" for v in existing):
        raise Conflict(f"The {signer_role.replace('_', ' ')} sign-off is already recorded; the other role must sign")
    await db.execute(text("""
        INSERT INTO ccb_votes (review_id, voter_id, voter_role, decision, comment)
        VALUES (:r, :v, :role, 'approve', :c)"""),
        {"r": review["id"], "v": signer_id, "role": f"emergency:{signer_role}", "c": justification})
    await audit(db, actor_id=signer_id, actor_kind="staff", action="ccb.emergency_signoff", entity_type="ccb_review",
                entity_id=review["id"], organization_id=ticket.organization_id,
                after={"role": signer_role, "justification": justification}, ip=ip)
    roles = {v["voter_role"] for v in existing} | {f"emergency:{signer_role}"}
    if roles >= {f"emergency:{r}" for r in EMERGENCY_ROLES}:
        await db.execute(text("UPDATE ccb_reviews SET is_emergency = true WHERE id = :id"), {"id": review["id"]})
        await _finalise(db, review, ticket, "approved", "Emergency change: retrospective review required",
                        emergency=True, actor_id=signer_id, ip=ip)
        return {"review_status": "approved", "emergency": True}
    return {"review_status": "open", "emergency": False, "awaiting": [r for r in EMERGENCY_ROLES
                                                                      if f"emergency:{r}" not in roles]}


async def _finalise(db: AsyncSession, review: dict[str, Any], ticket: Ticket, outcome: str, conditions: str, *,
                    emergency: bool, actor_id: UUID, ip: str | None) -> None:
    await db.execute(text("""UPDATE ccb_reviews SET status = CAST(:s AS ccb_status), decided_at = now(),
                             conditions = :c WHERE id = :id"""), {"s": outcome, "c": conditions, "id": review["id"]})
    await audit(db, actor_id=actor_id, actor_kind="staff", action="ccb.decision", entity_type="ccb_review",
                entity_id=review["id"], organization_id=ticket.organization_id,
                after={"outcome": outcome, "conditions": conditions, "emergency": emergency}, ip=ip)
    event = "ccb.approved" if outcome != "rejected" else "ccb.rejected"
    await emit(db, event_type=event, aggregate_type="ticket", aggregate_id=ticket.id,
               organization_id=ticket.organization_id,
               payload={"review_id": str(review["id"]), "outcome": outcome, "emergency": emergency})
