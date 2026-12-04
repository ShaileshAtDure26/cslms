"""Ticket (work item) domain service.

Isolation layers applied here (Wall 2) on top of PostgreSQL RLS (Wall 3):
* customers: own org only (RLS) + own tickets unless ``ticket.read_org``;
* scoped staff: only projects/orgs covered by their grants;
* every miss — absent, foreign or forbidden — is the same 404 (AUTH-03).
"""

from __future__ import annotations

import base64
import datetime as dt
import enum
import re
from uuid import UUID

from sqlalchemy import Select, and_, func, select, text, tuple_

from app.core.audit import audit, emit
from app.core.config import get_settings
from app.core.db import elevated
from app.core.errors import Conflict, Forbidden, NotFound, Unprocessable
from app.core.principal import RequestContext, utcnow
from app.models import (
    CUSTOMER_TYPES,
    INTERNAL_TYPES,
    Component,
    Organization,
    OrgKind,
    Project,
    ProjectCustomer,
    Status,
    Ticket,
    TicketComment,
    TicketTransition,
    User,
    WorkItemType,
)
from app.modules.config import workflow_rules
from app.modules.sla import service as sla
from app.modules.tickets import schemas as sc
from app.modules.tickets.hierarchy import check_no_cycle, check_parent
from app.modules.workflow.fsm import CUSTOMER_STAGE, TRANSITIONS, TransitionInput, allowed_targets
from app.modules.workflow.service import record_transition, transition

KEY_RE = re.compile(r"^[A-Z][A-Z0-9]{1,9}-\d{1,9}$")


# ------------------------------------------------------------ key allocation

_ALLOC = text("""
    INSERT INTO key_counters (organization_id, prefix, next_value) VALUES (:org, :prefix, 2)
    ON CONFLICT (organization_id, prefix) DO UPDATE SET next_value = key_counters.next_value + 1
    RETURNING next_value - 1
""")


async def allocate_key(ctx: RequestContext, org: Organization, project: Project) -> str:
    """F-05: per-scope counters. Customer items: ORG-n; internal items: PROJECT-n.
    Gap-tolerant, row-locked by the upsert, never reveals other tenants' volume."""
    prefix = project.key if org.kind == OrgKind.internal else org.short_code
    n = (await ctx.db.execute(_ALLOC, {"org": org.id, "prefix": prefix})).scalar_one()
    return f"{prefix}-{n}"


# ------------------------------------------------------------------- scoping

def scoped_select(ctx: RequestContext) -> Select[tuple[Ticket]]:
    p = ctx.principal
    stmt = select(Ticket)
    if p.is_customer:
        stmt = stmt.where(Ticket.organization_id == p.organization_id)   # redundant with RLS, by design
        if not p.has("ticket.read_org", org_id=p.organization_id):
            stmt = stmt.where(Ticket.reporter_id == p.user_id)
        return stmt
    if not p.has("ticket.read"):
        return stmt.where(text("false"))
    pids = p.project_ids
    if pids is not None:
        stmt = stmt.where(Ticket.project_id.in_(pids) if pids else text("false"))
    return stmt


async def resolve(ctx: RequestContext, ref: str, *, for_update: bool = False) -> Ticket:
    stmt = scoped_select(ctx)
    try:
        stmt = stmt.where(Ticket.id == UUID(ref))
    except ValueError:
        if not KEY_RE.match(ref):
            raise NotFound() from None
        stmt = stmt.where(Ticket.key == ref)
    if for_update:
        stmt = stmt.with_for_update()
    t = (await ctx.db.execute(stmt)).scalar_one_or_none()
    if t is None:
        raise NotFound()
    return t


# --------------------------------------------------------------- projections

def _customer_can_reopen(ctx: RequestContext, t: Ticket) -> bool:
    if not ctx.principal.has("ticket.read_org", org_id=t.organization_id):  # managers only (AUTH-06)
        return False
    if (t.status, Status.reopened) not in TRANSITIONS:
        return False
    ref = t.closed_at or t.updated_at
    return ref is not None and utcnow() - ref <= dt.timedelta(days=get_settings().reopen_grace_days)


async def to_customer(ctx: RequestContext, t: Ticket) -> sc.CustomerTicketOut:
    dup_key = None
    if t.canonical_ticket_id:
        dup_key = (await ctx.db.execute(
            select(Ticket.key).where(Ticket.id == t.canonical_ticket_id))).scalar_one_or_none()  # RLS-scoped
    return sc.CustomerTicketOut(
        id=t.id, key=t.key, type=t.type, title=t.title, description=t.description,
        stage=CUSTOMER_STAGE[t.status], priority=t.priority, component_id=t.component_id,
        environment_details=t.environment_details, business_impact=t.business_impact,
        resolution_summary=t.customer_resolution_summary, duplicate_of_key=dup_key,
        can_reopen=_customer_can_reopen(ctx, t), version=t.version,
        created_at=t.created_at, updated_at=t.updated_at)


def to_staff(ctx: RequestContext, t: Ticket, rules: workflow_rules.Rules | None = None) -> sc.StaffTicketOut:
    out = sc.StaffTicketOut.model_validate(t, from_attributes=True)
    out.customer_stage = CUSTOMER_STAGE[t.status]
    roles = ctx.principal.roles_for(org_id=t.organization_id, project_id=t.project_id)
    if rules is None:
        out.allowed_transitions = [s for s in allowed_targets(t.status) if TRANSITIONS[(t.status, s)].roles & roles]
    else:                                   # Phase 7.2: project rules (disabled / narrowed transitions, labels)
        out.allowed_transitions = workflow_rules.allowed_for(rules, t.status, roles)
        out.status_labels = workflow_rules.labels(rules)
    return out


async def staff_out(ctx: RequestContext, t: Ticket) -> sc.StaffTicketOut:
    rules, _ = await workflow_rules.load(ctx.db, t.project_id, cached=True)
    return to_staff(ctx, t, rules)


async def project_out(ctx: RequestContext, t: Ticket) -> sc.CustomerTicketOut | sc.StaffTicketOut:
    return await to_customer(ctx, t) if ctx.principal.is_customer else await staff_out(ctx, t)


# -------------------------------------------------------------------- create

async def create(ctx: RequestContext, body: sc.TicketCreateCustomer | sc.TicketCreateStaff, *,
                 enforce_required_fields: bool = True) -> Ticket:
    p = ctx.principal
    staff_body = body if isinstance(body, sc.TicketCreateStaff) else None

    # Tenant comes from the session for customers (AUTH-02) — never from input.
    if p.is_customer:
        org_id = p.organization_id
    else:
        org_id = staff_body.organization_id if staff_body and staff_body.organization_id else p.internal_org_id
    org = (await ctx.db.execute(select(Organization).where(Organization.id == org_id))).scalar_one_or_none()
    if org is None or not org.is_active:
        raise NotFound()

    project = (await ctx.db.execute(select(Project).where(Project.id == body.project_id))).scalar_one_or_none()
    if project is None or not project.is_active:
        raise NotFound()
    if org.kind == OrgKind.customer:
        subscribed = (await ctx.db.execute(select(ProjectCustomer).where(
            ProjectCustomer.project_id == project.id, ProjectCustomer.organization_id == org.id))).first()
        if not subscribed:
            raise NotFound()

    wtype = WorkItemType(body.type)
    if org.kind == OrgKind.customer and wtype not in CUSTOMER_TYPES:
        raise Unprocessable("Internal work item types cannot belong to a customer organization")
    if org.kind == OrgKind.internal and wtype in INTERNAL_TYPES:
        p.require("ticket.create_internal", project_id=project.id)
    else:
        p.require("ticket.create", org_id=org.id, project_id=project.id)
    if p.is_staff and p.project_ids is not None and project.id not in p.project_ids:
        raise NotFound()

    if body.component_id:
        comp = (await ctx.db.execute(select(Component).where(
            Component.id == body.component_id, Component.project_id == project.id))).scalar_one_or_none()
        if comp is None:
            raise Unprocessable("component_id does not belong to the project")

    # F-19: internal engineering items (epic/story/task/sub-task) need no customer triage and start
    # ready for planning; customer-originated items always start in New and go through triage.
    initial = Status.triaged if wtype in INTERNAL_TYPES else Status.new
    t = Ticket(
        key=await allocate_key(ctx, org, project), organization_id=org.id, project_id=project.id,
        reporter_id=p.user_id, type=wtype, status=initial, title=body.title,
        description=body.description, component_id=body.component_id,
        environment_details=body.environment_details, business_impact=body.business_impact)
    if staff_body:
        if (staff_body.severity or staff_body.priority) and not _may_prioritise(p, org.kind, org.id, project.id):
            raise Forbidden("Missing permission: ticket.triage")
        t.severity, t.priority = staff_body.severity, staff_body.priority
        t.parent_id, t.story_points = staff_body.parent_id, staff_body.story_points
        if staff_body.parent_id:
            parent = await resolve(ctx, str(staff_body.parent_id))  # must be visible to the caller
            check_parent(wtype, parent.type)
        t.labels = staff_body.labels
        if staff_body.assignee_id:
            p.require("ticket.assign", org_id=org.id, project_id=project.id)
            await _check_assignee(ctx, staff_body.assignee_id)
            t.assignee_id = staff_body.assignee_id
        if staff_body.sprint_id:
            await _check_sprint(ctx, staff_body.sprint_id, project.id)
            t.sprint_id = staff_body.sprint_id
    ctx.db.add(t)
    await ctx.db.flush()
    await ctx.db.refresh(t)

    # Phase 7.1: custom fields (automated intake — e-mail, QA failures — cannot fill required fields).
    from app.modules.config.fields import apply_values
    await apply_values(ctx, t, body.custom_fields, on_create=True, enforce_required=enforce_required_fields)
    await record_transition(ctx, t, None, initial,
                            "created" if initial == Status.new else "created (internal work item, ready for planning)")
    async with elevated(ctx.db):
        await sla.on_create(ctx.db, t, utcnow())
        await ctx.db.flush()
    await audit(ctx.db, actor_id=p.user_id, actor_kind=p.kind, action="ticket.create", entity_type="ticket",
                entity_id=t.id, organization_id=t.organization_id,
                after={"key": t.key, "type": t.type.value, "project_id": str(t.project_id)}, ip=ctx.ip)
    await emit(ctx.db, event_type="ticket.created", aggregate_type="ticket", aggregate_id=t.id,
               organization_id=t.organization_id, payload={"key": t.key})
    return t


# -------------------------------------------------------------------- update

_CUSTOMER_EDITABLE_STATES = {Status.new, Status.waiting_for_reporter}


def _may_prioritise(p, org_kind: OrgKind, org_id: UUID, project_id: UUID) -> bool:
    """Customer items: triage roles only (priority drives the customer's SLA). Internal work items carry
    no SLA, so the engineering lead who owns the backlog (dev.manage) may prioritise them too."""
    if p.has("ticket.triage", org_id=org_id, project_id=project_id):
        return True
    return org_kind == OrgKind.internal and p.has("dev.manage", project_id=project_id)


async def _check_assignee(ctx: RequestContext, user_id: UUID) -> None:
    u = (await ctx.db.execute(select(User).where(User.id == user_id))).scalar_one_or_none()
    if u is None or u.kind.value != "staff" or u.status.value != "active":
        raise Unprocessable("Assignee must be an active staff user")


async def _check_sprint(ctx: RequestContext, sprint_id: UUID, project_id: UUID) -> None:
    sp = (await ctx.db.execute(text("SELECT project_id, state FROM sprints WHERE id = :s"),
                               {"s": sprint_id})).mappings().first()
    if sp is None or sp["project_id"] != project_id:
        raise Unprocessable("Sprint not found in this project")
    if sp["state"] == "completed":
        raise Unprocessable("Items cannot be added to a completed sprint")


async def update(ctx: RequestContext, ref: str, body: sc.TicketUpdateCustomer | sc.TicketUpdateStaff) -> Ticket:
    p = ctx.principal
    t = await resolve(ctx, ref, for_update=True)
    if t.version != body.version:
        raise Conflict("The ticket was modified by someone else; reload and retry (optimistic lock)")
    changes = body.model_dump(exclude_unset=True, exclude={"version"})
    if not changes:
        return t

    if p.is_customer:
        if t.reporter_id != p.user_id or t.status not in _CUSTOMER_EDITABLE_STATES:
            raise Forbidden("This request can no longer be edited")
    else:
        p.require("ticket.update", org_id=t.organization_id, project_id=t.project_id)
        if {"severity", "priority"} & changes.keys():
            internal = t.organization_id == p.internal_org_id
            if not _may_prioritise(p, OrgKind.internal if internal else OrgKind.customer,
                                   t.organization_id, t.project_id):
                p.require("ticket.triage", org_id=t.organization_id, project_id=t.project_id)
        if "assignee_id" in changes:
            p.require("ticket.assign", org_id=t.organization_id, project_id=t.project_id)
            if changes["assignee_id"] is not None:
                await _check_assignee(ctx, changes["assignee_id"])
        if changes.get("parent_id"):
            if changes["parent_id"] == t.id:
                raise Unprocessable("A ticket cannot be its own parent")
            parent = await resolve(ctx, str(changes["parent_id"]))
            check_parent(t.type, parent.type)
            await check_no_cycle(ctx.db, t.id, parent.id)
        if changes.get("sprint_id"):
            await _check_sprint(ctx, changes["sprint_id"], t.project_id)
        if "labels" in changes and changes["labels"] is None:
            changes["labels"] = []
        if changes.get("component_id"):
            ok = (await ctx.db.execute(select(Component.id).where(
                Component.id == changes["component_id"], Component.project_id == t.project_id))).first()
            if not ok:
                raise Unprocessable("component_id does not belong to the project")

    def plain(v: object) -> object:
        if isinstance(v, list):
            return list(v)
        return None if v is None else (v.value if isinstance(v, enum.Enum) else str(v))

    before = {k: getattr(t, k) for k in changes}
    for k, v in changes.items():
        setattr(t, k, v)
    await ctx.db.flush()
    if {"priority", "component_id"} & changes.keys():
        async with elevated(ctx.db):
            await sla.on_priority_change(ctx.db, t, utcnow())
            await ctx.db.flush()
    await ctx.db.refresh(t)
    await audit(ctx.db, actor_id=p.user_id, actor_kind=p.kind, action="ticket.update", entity_type="ticket",
                entity_id=t.id, organization_id=t.organization_id,
                before={k: plain(v) for k, v in before.items()},
                after={k: plain(v) for k, v in changes.items()}, ip=ctx.ip)
    return t


# -------------------------------------------------------------------- search

def _encode_cursor(t: Ticket) -> str:
    return base64.urlsafe_b64encode(f"{t.created_at.isoformat()}|{t.id}".encode()).decode()


def _decode_cursor(c: str) -> tuple[dt.datetime, UUID]:
    try:
        ts, tid = base64.urlsafe_b64decode(c.encode()).decode().split("|")
        return dt.datetime.fromisoformat(ts), UUID(tid)
    except Exception:  # noqa: BLE001 — any malformed cursor is a client error
        raise Unprocessable("Invalid cursor") from None


async def search(ctx: RequestContext, f: sc.SearchRequest, *, with_facets: bool = False) -> sc.TicketPage:
    stmt = scoped_select(ctx)
    conds = []
    if f.q:
        q = f.q.strip()
        if KEY_RE.match(q.upper()):
            conds.append(Ticket.key == q.upper())
        else:
            conds.append(text("tickets.search_vector @@ websearch_to_tsquery('english', :q)").bindparams(q=q))
    if f.status:
        if ctx.principal.is_customer:
            raise Unprocessable("Filter by 'stage' instead of internal status")
        conds.append(Ticket.status.in_(f.status))
    if f.stage:
        wanted = [st for st, label in CUSTOMER_STAGE.items() if label in set(f.stage)]
        conds.append(Ticket.status.in_(wanted) if wanted else text("false"))
    if f.type:
        conds.append(Ticket.type.in_(f.type))
    if f.project_id:
        conds.append(Ticket.project_id == f.project_id)
    if f.organization_id and ctx.principal.is_staff:
        conds.append(Ticket.organization_id == f.organization_id)
    if f.assignee_id and ctx.principal.is_staff:
        conds.append(Ticket.assignee_id == f.assignee_id)
    if f.severity and ctx.principal.is_staff:
        conds.append(Ticket.severity.in_(f.severity))
    if f.priority:
        conds.append(Ticket.priority.in_(f.priority))
    if f.labels and ctx.principal.is_staff:
        conds.append(Ticket.labels.contains(f.labels))
    if f.parent_id and ctx.principal.is_staff:
        conds.append(Ticket.parent_id == f.parent_id)
    if f.sprint_id and ctx.principal.is_staff:
        conds.append(Ticket.sprint_id == f.sprint_id)
    if f.created_from:
        conds.append(Ticket.created_at >= f.created_from)
    if f.created_to:
        conds.append(Ticket.created_at < f.created_to)
    if f.fields:
        from app.modules.config.fields import search_condition
        sql, params = search_condition(f.fields)
        conds.append(text(sql).bindparams(**params))
    if conds:
        stmt = stmt.where(and_(*conds))

    facets = None
    if with_facets:
        # Facets are computed from the SAME scoped statement (SEC-T03): no foreign counts.
        sub = stmt.with_only_columns(Ticket.status).subquery()
        rows = (await ctx.db.execute(select(sub.c.status, func.count()).group_by(sub.c.status))).all()
        if ctx.principal.is_customer:
            stage_counts: dict[str, int] = {}
            for st, n in rows:
                stage_counts[CUSTOMER_STAGE[st]] = stage_counts.get(CUSTOMER_STAGE[st], 0) + n
            facets = {"stage": stage_counts}
        else:
            facets = {"status": {st.value: n for st, n in rows}}

    if f.cursor:
        ts, tid = _decode_cursor(f.cursor)
        stmt = stmt.where(tuple_(Ticket.created_at, Ticket.id) < tuple_(ts, tid))
    stmt = stmt.order_by(Ticket.created_at.desc(), Ticket.id.desc()).limit(f.limit + 1)
    rows_t = list((await ctx.db.execute(stmt)).scalars())
    nxt = _encode_cursor(rows_t[f.limit - 1]) if len(rows_t) > f.limit else None
    rows_t = rows_t[: f.limit]
    items = [await project_out(ctx, t) for t in rows_t]
    return sc.TicketPage(items=items, next_cursor=nxt, facets=facets)  # type: ignore[arg-type]


# ------------------------------------------------------------------ comments

async def list_comments(ctx: RequestContext, ref: str, *, limit: int = 100,
                        before: dt.datetime | None = None) -> list[sc.CustomerCommentOut] | list[sc.StaffCommentOut]:
    """Latest ``limit`` comments (max 100, REP-06) in chronological order; ``before`` pages back in time."""
    t = await resolve(ctx, ref)
    p = ctx.principal
    limit = max(1, min(limit, get_settings().page_size_max))
    stmt = (select(TicketComment, User.display_name, User.kind)
            .outerjoin(User, User.id == TicketComment.author_id)   # RLS hides staff users from customers
            .where(TicketComment.ticket_id == t.id)
            .order_by(TicketComment.created_at.desc(), TicketComment.id.desc()).limit(limit))
    if before is not None:
        stmt = stmt.where(TicketComment.created_at < before)
    if p.is_customer:
        # Explicit filter in addition to the RLS policy (defence in depth, SEC-T06).
        stmt = stmt.where(TicketComment.is_internal.is_(False))
        return [sc.CustomerCommentOut(id=c.id, content=c.content, created_at=c.created_at,
                                      author_name=name if name and kind and kind.value == "customer" else "Support Team")
                for c, name, kind in reversed((await ctx.db.execute(stmt)).all())]
    if not p.has("ticket.read_internal", org_id=t.organization_id, project_id=t.project_id):
        stmt = stmt.where(TicketComment.is_internal.is_(False))
    return [sc.StaffCommentOut(id=c.id, content=c.content, author_id=c.author_id, author_name=name or "Unknown",
                               audience="internal" if c.is_internal else "public", created_at=c.created_at)
            for c, name, kind in reversed((await ctx.db.execute(stmt)).all())]


async def add_comment(ctx: RequestContext, ref: str,
                      body: sc.CommentCreateCustomer | sc.CommentCreateStaff) -> TicketComment:
    t = await resolve(ctx, ref)
    p = ctx.principal
    if p.is_customer:
        is_internal = False
        p.require("comment.public", org_id=t.organization_id)
    else:
        assert isinstance(body, sc.CommentCreateStaff)
        is_internal = body.audience == "internal"
        p.require("comment.internal" if is_internal else "comment.public",
                  org_id=t.organization_id, project_id=t.project_id)
    c = TicketComment(ticket_id=t.id, organization_id=t.organization_id, author_id=p.user_id,
                      content=body.content, is_internal=is_internal)
    ctx.db.add(c)
    await ctx.db.flush()
    await ctx.db.refresh(c)
    if not is_internal and p.is_staff and t.first_responded_at is None:
        t.first_responded_at = utcnow()          # SLA first response (SLA-01)
        async with elevated(ctx.db):
            await sla.on_first_response(ctx.db, t, utcnow())
            await ctx.db.flush()
    await audit(ctx.db, actor_id=p.user_id, actor_kind=p.kind,
                action="note.create" if is_internal else "comment.create", entity_type="ticket_comment",
                entity_id=c.id, organization_id=t.organization_id,
                after={"ticket_id": str(t.id), "is_internal": is_internal}, ip=ctx.ip)
    await emit(ctx.db, event_type="note.created" if is_internal else "comment.created",
               aggregate_type="ticket", aggregate_id=t.id, organization_id=t.organization_id,
               payload={"comment_id": str(c.id), "is_internal": is_internal})
    mentions = [m for m in dict.fromkeys(getattr(body, "mentions", []) or []) if m != p.user_id]
    if mentions:
        await _apply_mentions(ctx, t, c, mentions)
    if p.is_customer and t.status == Status.waiting_for_reporter:
        await _resume_after_reporter_reply(ctx, t)
    return c


async def _apply_mentions(ctx: RequestContext, t: Ticket, c: TicketComment, user_ids: list[UUID]) -> None:
    """Mentioned people must be active staff; they become watchers and are notified. Whether they may
    actually read the item (and an internal note) is re-checked per recipient by the dispatcher (NOT-02)."""
    async with elevated(ctx.db):   # staff directory lookup independent of the caller's org scope
        ok = set((await ctx.db.execute(text(
            "SELECT id FROM users WHERE id = ANY(:ids) AND kind = 'staff' AND status = 'active'"),
            {"ids": user_ids})).scalars())
    if any(u not in ok for u in user_ids):
        raise Unprocessable("Only active staff can be mentioned")
    await ctx.db.execute(text("""INSERT INTO ticket_watchers (ticket_id, organization_id, user_id)
                                SELECT :t, :o, unnest(CAST(:ids AS uuid[])) ON CONFLICT DO NOTHING"""),
                         {"t": t.id, "o": t.organization_id, "ids": user_ids})
    await emit(ctx.db, event_type="mention.created", aggregate_type="ticket", aggregate_id=t.id,
               organization_id=t.organization_id,
               payload={"comment_id": str(c.id), "user_ids": [str(u) for u in user_ids]})


async def _resume_after_reporter_reply(ctx: RequestContext, t: Ticket) -> None:
    """E2E-10: the reporter's reply ends 'Waiting for Reporter' and resumes the SLA clock.
    The ticket returns to the state it was in before waiting (new -> triaged)."""
    prev = (await ctx.db.execute(text("""
        SELECT from_status::text FROM ticket_transitions
         WHERE ticket_id = :t AND to_status = 'waiting_for_reporter' ORDER BY created_at DESC LIMIT 1"""),
        {"t": t.id})).scalar_one_or_none()
    target = {"in_progress": Status.in_progress, "assigned": Status.assigned}.get(prev or "", Status.triaged)
    locked = (await ctx.db.execute(select(Ticket).where(Ticket.id == t.id).with_for_update())).scalar_one()
    await transition(ctx, locked, target, TransitionInput(reason="Reporter replied"), system_actor=True)


async def history(ctx: RequestContext, ref: str) -> list[sc.TransitionOut]:
    t = await resolve(ctx, ref)
    ctx.principal.require("ticket.read_internal", org_id=t.organization_id, project_id=t.project_id)
    rows = (await ctx.db.execute(select(TicketTransition).where(TicketTransition.ticket_id == t.id)
                                 .order_by(TicketTransition.created_at))).scalars()
    return [sc.TransitionOut(id=r.id, from_status=r.from_status, to_status=r.to_status, actor_id=r.actor_id,
                             reason=r.reason, created_at=r.created_at) for r in rows]

