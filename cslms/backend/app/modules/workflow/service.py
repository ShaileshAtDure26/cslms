"""The ONLY code path that changes ``tickets.status`` (WF-01, SEC-T10).

UI, API, bulk operations, SCM webhooks (DEV-04/05) and deployment webhooks
(REL-04) all call :func:`transition`.
"""

from __future__ import annotations

import uuid
from typing import Any
from uuid import UUID

from sqlalchemy import insert, select

from app.core.audit import audit, emit
from app.core.config import get_settings
from app.core.db import elevated
from app.core.errors import Forbidden, InvalidTransition, PreconditionFailed
from app.core.principal import RequestContext, utcnow
from app.models import Status, Ticket, TicketComment, TicketTransition
from app.modules.ccb import service as ccb
from app.modules.sla import service as sla
from app.modules.workflow.fsm import TRANSITIONS, GuardContext, TransitionInput, allowed_targets

# Fields a transition payload may set, per target state. Anything else is ignored
# by the schema layer; this map decides which values are *applied*.
_APPLY_FIELDS: dict[Status, tuple[str, ...]] = {
    Status.triaged: ("severity", "priority"),
    Status.assigned: ("assignee_id",),
    Status.duplicate: ("canonical_ticket_id",),
    Status.blocked: ("blocked_reason_code",),
    Status.resolved: ("fix_version", "resolution_code", "customer_resolution_summary"),
    Status.in_verification: ("target_environment_id",),
}


async def record_transition(ctx: RequestContext, ticket: Ticket, frm: Status | None, to: Status,
                            reason: str | None, payload: dict[str, Any] | None = None) -> None:
    """Append lifecycle history. Plain INSERT without RETURNING: customers may write
    history for their own actions (reopen/confirm) but RLS forbids them reading it."""
    await ctx.db.execute(insert(TicketTransition).values(
        id=uuid.uuid4(), ticket_id=ticket.id, organization_id=ticket.organization_id, from_status=frm,
        to_status=to, actor_id=ctx.principal.user_id, reason=reason, payload=payload or {}))


async def lock_ticket(ctx: RequestContext, ticket_id: UUID) -> Ticket | None:
    stmt = select(Ticket).where(Ticket.id == ticket_id).with_for_update()
    return (await ctx.db.execute(stmt)).scalar_one_or_none()


async def transition(ctx: RequestContext, ticket: Ticket, to: Status, data: TransitionInput,
                     *, system_actor: bool = False) -> Ticket:
    p = ctx.principal
    frm = ticket.status
    rule = TRANSITIONS.get((frm, to))
    if rule is None:
        raise InvalidTransition(
            f"Transition {frm.value} -> {to.value} is not permitted",
            errors=[{"allowed": [s.value for s in allowed_targets(frm)]}])

    extra: list[str] = []
    if not system_actor:
        actor_roles = p.roles_for(org_id=ticket.organization_id, project_id=ticket.project_id)
        if not (actor_roles & rule.roles):
            raise Forbidden(f"Your role is not authorised for {frm.value} -> {to.value}")
        # Phase 7.2: project rules may only add to the base rule (disable, narrow roles, require more).
        from app.modules.config import workflow_rules
        extra = await workflow_rules.enforce(ctx, ticket, frm, to, data.reason, actor_roles)

    gctx = GuardContext(db=ctx.db, ticket=ticket, to=to, data=data, actor_id=p.user_id,
                        reopen_grace_days=get_settings().reopen_grace_days)
    failures = [msg for guard in rule.guards if (msg := await guard(gctx))] + extra
    if failures:
        raise PreconditionFailed("; ".join(failures), errors=[{"guard": m} for m in failures])

    before = {"status": frm.value, "assignee_id": ticket.assignee_id, "severity": ticket.severity,
              "priority": ticket.priority}
    applied: dict[str, Any] = {}
    for f in _APPLY_FIELDS.get(to, ()):
        if data.fields.get(f) is not None:
            setattr(ticket, f, data.fields[f])
            applied[f] = data.fields[f]

    now = utcnow()
    ticket.status = to
    ticket.status_reason = data.reason
    if to == Status.resolved:
        ticket.resolved_at = now
    if to in (Status.closed, Status.rejected, Status.duplicate):
        ticket.closed_at = now
    if to == Status.reopened:
        ticket.closed_at = None
        ticket.resolved_at = None
    if frm == Status.blocked:
        ticket.blocked_reason_code = None
    if to == Status.rejected and data.reason:
        ticket.customer_resolution_summary = data.reason
    await ctx.db.flush()

    await record_transition(ctx, ticket, frm, to, data.reason, {k: str(v) for k, v in applied.items()})
    # Customer-visible rationale is published as a PUBLIC comment so the
    # customer sees why (spec §4: "Rejected requires customer-visible rationale").
    public_reply = bool(rule.customer_visible_reason and data.reason)
    if public_reply:
        ctx.db.add(TicketComment(ticket_id=ticket.id, organization_id=ticket.organization_id,
                                 author_id=p.user_id, content=data.reason, is_internal=False))
    async with elevated(ctx.db):          # SLA bookkeeping is platform-owned (SLA-01..03)
        if "priority" in applied:
            await sla.on_priority_change(ctx.db, ticket, now)
        if public_reply and p.is_staff and ticket.first_responded_at is None:
            ticket.first_responded_at = now
            await sla.on_first_response(ctx.db, ticket, now)
        await sla.on_transition(ctx.db, ticket, frm, to, now)
        await ctx.db.flush()
    # CCB-01: entering pending_ccb opens a review; leaving it undecided withdraws it.
    if to == Status.pending_ccb:
        await ccb.ensure_review(ctx.db, ticket, p.user_id)
    elif frm == Status.pending_ccb and to != Status.assigned:
        await ccb.withdraw_open(ctx.db, ticket)
    await audit(ctx.db, actor_id=p.user_id, actor_kind=p.kind, action="ticket.transition",
                entity_type="ticket", entity_id=ticket.id, organization_id=ticket.organization_id,
                before={k: (v.value if hasattr(v, "value") else v) for k, v in before.items()},
                after={"status": to.value, "reason": data.reason, **{k: str(v) for k, v in applied.items()}},
                ip=ctx.ip)
    await emit(ctx.db, event_type="ticket.transitioned", aggregate_type="ticket", aggregate_id=ticket.id,
               organization_id=ticket.organization_id, payload={"from": frm.value, "to": to.value})
    return ticket
