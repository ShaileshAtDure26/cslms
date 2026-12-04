"""SQLAlchemy ORM mappings.

The physical schema is owned by the SQL migrations (``migrations/sql``); these
classes map the subset the application manipulates through the ORM. Module
tables used only by guards/reports are queried with SQLAlchemy Core text.
"""

from __future__ import annotations

import datetime as dt
import enum
from decimal import Decimal
from uuid import UUID

from sqlalchemy import Boolean, DateTime, Float, ForeignKey, Integer, Numeric, String, Text
from sqlalchemy import Enum as SAEnum
from sqlalchemy.dialects.postgresql import ARRAY, CITEXT, INET, JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


def pg_enum(enum_cls: type[enum.Enum], name: str) -> SAEnum:
    return SAEnum(enum_cls, name=name, create_type=False, values_callable=lambda e: [m.value for m in e])


class OrgKind(enum.StrEnum):
    internal = "internal"
    customer = "customer"


class PrincipalKind(enum.StrEnum):
    customer = "customer"
    staff = "staff"
    service = "service"


class UserStatus(enum.StrEnum):
    invited = "invited"
    active = "active"
    suspended = "suspended"
    deactivated = "deactivated"


class ScopeType(enum.StrEnum):
    global_ = "global"
    organization = "organization"
    project = "project"


class WorkItemType(enum.StrEnum):
    request = "request"
    defect = "defect"
    enhancement = "enhancement"
    incident = "incident"
    epic = "epic"
    story = "story"
    task = "task"
    subtask = "subtask"


CUSTOMER_TYPES = frozenset({WorkItemType.request, WorkItemType.defect, WorkItemType.enhancement, WorkItemType.incident})
INTERNAL_TYPES = frozenset(set(WorkItemType) - CUSTOMER_TYPES)


class Status(enum.StrEnum):
    new = "new"
    triaged = "triaged"
    in_analysis = "in_analysis"
    pending_ccb = "pending_ccb"
    assigned = "assigned"
    in_progress = "in_progress"
    blocked = "blocked"
    waiting_for_reporter = "waiting_for_reporter"
    resolved = "resolved"
    in_verification = "in_verification"
    verified = "verified"
    released = "released"
    closed = "closed"
    rejected = "rejected"
    reopened = "reopened"
    duplicate = "duplicate"


TERMINAL_STATUSES = frozenset({Status.closed, Status.released, Status.rejected, Status.duplicate})


class Severity(enum.StrEnum):
    low = "low"
    medium = "medium"
    high = "high"
    critical = "critical"


class Priority(enum.StrEnum):
    p4 = "p4"
    p3 = "p3"
    p2 = "p2"
    p1 = "p1"


_ts = DateTime(timezone=True)


class Organization(Base):
    __tablename__ = "organizations"
    id: Mapped[UUID] = mapped_column(primary_key=True, server_default="gen_random_uuid()")
    name: Mapped[str] = mapped_column(String(255))
    short_code: Mapped[str] = mapped_column(String(10))
    kind: Mapped[OrgKind] = mapped_column(pg_enum(OrgKind, "org_kind"))
    tenant_tier: Mapped[str] = mapped_column(String(50), server_default="standard")
    is_active: Mapped[bool] = mapped_column(Boolean, server_default="true")
    settings: Mapped[dict] = mapped_column(JSONB, server_default="{}")
    legal_hold_reason: Mapped[str | None] = mapped_column(Text)
    business_calendar_id: Mapped[UUID | None]
    created_at: Mapped[dt.datetime] = mapped_column(_ts, server_default="clock_timestamp()")
    updated_at: Mapped[dt.datetime] = mapped_column(_ts, server_default="clock_timestamp()")


class User(Base):
    __tablename__ = "users"
    id: Mapped[UUID] = mapped_column(primary_key=True, server_default="gen_random_uuid()")
    organization_id: Mapped[UUID] = mapped_column(ForeignKey("organizations.id"))
    email: Mapped[str] = mapped_column(CITEXT)
    display_name: Mapped[str] = mapped_column(String(255))
    kind: Mapped[PrincipalKind] = mapped_column(pg_enum(PrincipalKind, "principal_kind"))
    status: Mapped[UserStatus] = mapped_column(pg_enum(UserStatus, "user_status"), server_default="active")
    password_hash: Mapped[str | None] = mapped_column(Text)
    mfa_secret: Mapped[str | None] = mapped_column(Text)
    mfa_enabled: Mapped[bool] = mapped_column(Boolean, server_default="false")
    timezone: Mapped[str] = mapped_column(String(64), server_default="UTC")
    failed_logins: Mapped[int] = mapped_column(Integer, server_default="0")
    locked_until: Mapped[dt.datetime | None] = mapped_column(_ts)
    last_login_at: Mapped[dt.datetime | None] = mapped_column(_ts)
    external_idp_id: Mapped[UUID | None]
    external_subject: Mapped[str | None] = mapped_column(String(255))
    scim_external_id: Mapped[str | None] = mapped_column(String(255))
    created_at: Mapped[dt.datetime] = mapped_column(_ts, server_default="clock_timestamp()")
    updated_at: Mapped[dt.datetime] = mapped_column(_ts, server_default="clock_timestamp()")


class UserRole(Base):
    __tablename__ = "user_roles"
    id: Mapped[UUID] = mapped_column(primary_key=True, server_default="gen_random_uuid()")
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    role_code: Mapped[str] = mapped_column(String(50))
    scope_type: Mapped[ScopeType] = mapped_column(pg_enum(ScopeType, "scope_type"))
    scope_id: Mapped[UUID | None]
    granted_by: Mapped[UUID | None]
    valid_from: Mapped[dt.datetime] = mapped_column(_ts, server_default="clock_timestamp()")
    valid_to: Mapped[dt.datetime | None] = mapped_column(_ts)
    created_at: Mapped[dt.datetime] = mapped_column(_ts, server_default="clock_timestamp()")


class RefreshToken(Base):
    __tablename__ = "refresh_tokens"
    id: Mapped[UUID] = mapped_column(primary_key=True, server_default="gen_random_uuid()")
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    family_id: Mapped[UUID]
    token_hash: Mapped[str] = mapped_column(String(64))
    expires_at: Mapped[dt.datetime] = mapped_column(_ts)
    used_at: Mapped[dt.datetime | None] = mapped_column(_ts)
    revoked_at: Mapped[dt.datetime | None] = mapped_column(_ts)
    ip: Mapped[str | None] = mapped_column(INET)
    user_agent: Mapped[str | None] = mapped_column(String(255))
    created_at: Mapped[dt.datetime] = mapped_column(_ts, server_default="clock_timestamp()")


class Project(Base):
    __tablename__ = "projects"
    id: Mapped[UUID] = mapped_column(primary_key=True, server_default="gen_random_uuid()")
    organization_id: Mapped[UUID] = mapped_column(ForeignKey("organizations.id"))
    product_id: Mapped[UUID | None]
    key: Mapped[str] = mapped_column(String(10))
    name: Mapped[str] = mapped_column(String(255))
    description: Mapped[str] = mapped_column(Text, server_default="")
    is_active: Mapped[bool] = mapped_column(Boolean, server_default="true")
    created_at: Mapped[dt.datetime] = mapped_column(_ts, server_default="clock_timestamp()")
    updated_at: Mapped[dt.datetime] = mapped_column(_ts, server_default="clock_timestamp()")


class ProjectCustomer(Base):
    __tablename__ = "project_customers"
    project_id: Mapped[UUID] = mapped_column(ForeignKey("projects.id"), primary_key=True)
    organization_id: Mapped[UUID] = mapped_column(ForeignKey("organizations.id"), primary_key=True)


class Component(Base):
    __tablename__ = "components"
    id: Mapped[UUID] = mapped_column(primary_key=True, server_default="gen_random_uuid()")
    project_id: Mapped[UUID] = mapped_column(ForeignKey("projects.id"))
    name: Mapped[str] = mapped_column(String(255))
    is_customer_visible: Mapped[bool] = mapped_column(Boolean, server_default="true")


class Ticket(Base):
    __tablename__ = "tickets"
    id: Mapped[UUID] = mapped_column(primary_key=True, server_default="gen_random_uuid()")
    key: Mapped[str] = mapped_column(String(30))
    organization_id: Mapped[UUID] = mapped_column(ForeignKey("organizations.id"))
    project_id: Mapped[UUID] = mapped_column(ForeignKey("projects.id"))
    parent_id: Mapped[UUID | None] = mapped_column(ForeignKey("tickets.id"))
    reporter_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    assignee_id: Mapped[UUID | None] = mapped_column(ForeignKey("users.id"))
    component_id: Mapped[UUID | None]
    type: Mapped[WorkItemType] = mapped_column(pg_enum(WorkItemType, "work_item_type"))
    status: Mapped[Status] = mapped_column(pg_enum(Status, "work_item_status"), server_default="new")
    severity: Mapped[Severity | None] = mapped_column(pg_enum(Severity, "severity_level"))
    priority: Mapped[Priority | None] = mapped_column(pg_enum(Priority, "priority_level"))
    title: Mapped[str] = mapped_column(String(255))
    description: Mapped[str] = mapped_column(Text, server_default="")
    environment_details: Mapped[str] = mapped_column(Text, server_default="")
    business_impact: Mapped[str] = mapped_column(Text, server_default="")
    arch_risk_score: Mapped[int] = mapped_column(Integer, server_default="0")
    is_breaking_change: Mapped[bool] = mapped_column(Boolean, server_default="false")
    story_points: Mapped[Decimal | None] = mapped_column(Numeric(6, 1))
    sprint_id: Mapped[UUID | None]
    labels: Mapped[list[str]] = mapped_column(ARRAY(Text), server_default="{}")
    backlog_rank: Mapped[float | None] = mapped_column(Float)
    resolution_code: Mapped[str | None] = mapped_column(String(50))
    fix_version: Mapped[str | None] = mapped_column(String(50))
    fix_release_id: Mapped[UUID | None]
    target_environment_id: Mapped[UUID | None]
    customer_resolution_summary: Mapped[str] = mapped_column(Text, server_default="")
    status_reason: Mapped[str | None] = mapped_column(Text)
    blocked_reason_code: Mapped[str | None] = mapped_column(String(50))
    canonical_ticket_id: Mapped[UUID | None] = mapped_column(ForeignKey("tickets.id"))
    first_responded_at: Mapped[dt.datetime | None] = mapped_column(_ts)
    resolved_at: Mapped[dt.datetime | None] = mapped_column(_ts)
    closed_at: Mapped[dt.datetime | None] = mapped_column(_ts)
    sla_due_at: Mapped[dt.datetime | None] = mapped_column(_ts)
    version: Mapped[int] = mapped_column(Integer, server_default="1")
    created_at: Mapped[dt.datetime] = mapped_column(_ts, server_default="clock_timestamp()")
    updated_at: Mapped[dt.datetime] = mapped_column(_ts, server_default="clock_timestamp()")

    __mapper_args__ = {"version_id_col": version}  # optimistic concurrency


class TicketComment(Base):
    __tablename__ = "ticket_comments"
    id: Mapped[UUID] = mapped_column(primary_key=True, server_default="gen_random_uuid()")
    ticket_id: Mapped[UUID]
    organization_id: Mapped[UUID]
    author_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    content: Mapped[str] = mapped_column(Text)
    is_internal: Mapped[bool] = mapped_column(Boolean)
    created_at: Mapped[dt.datetime] = mapped_column(_ts, server_default="clock_timestamp()")
    edited_at: Mapped[dt.datetime | None] = mapped_column(_ts)


class TicketTransition(Base):
    __tablename__ = "ticket_transitions"
    id: Mapped[UUID] = mapped_column(primary_key=True, server_default="gen_random_uuid()")
    ticket_id: Mapped[UUID]
    organization_id: Mapped[UUID]
    from_status: Mapped[Status | None] = mapped_column(pg_enum(Status, "work_item_status"))
    to_status: Mapped[Status] = mapped_column(pg_enum(Status, "work_item_status"))
    actor_id: Mapped[UUID]
    reason: Mapped[str | None] = mapped_column(Text)
    payload: Mapped[dict] = mapped_column(JSONB, server_default="{}")
    created_at: Mapped[dt.datetime] = mapped_column(_ts, server_default="clock_timestamp()")


class AuditLog(Base):
    __tablename__ = "audit_logs"
    id: Mapped[UUID] = mapped_column(primary_key=True, server_default="gen_random_uuid()")
    seq: Mapped[int] = mapped_column(Integer)  # identity; read-only
    actor_id: Mapped[UUID | None]
    actor_kind: Mapped[str] = mapped_column(String(20))
    organization_id: Mapped[UUID | None]
    action: Mapped[str] = mapped_column(String(100))
    entity_type: Mapped[str] = mapped_column(String(50))
    entity_id: Mapped[UUID | None]
    before_state: Mapped[dict | None] = mapped_column(JSONB)
    after_state: Mapped[dict | None] = mapped_column(JSONB)
    correlation_id: Mapped[str | None] = mapped_column(String(64))
    ip: Mapped[str | None] = mapped_column(INET)
    prev_hash: Mapped[str | None] = mapped_column(String(64))     # NULL until sealed
    row_hash: Mapped[str | None] = mapped_column(String(64))
    chain_pos: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[dt.datetime] = mapped_column(_ts)


class OutboxEvent(Base):
    __tablename__ = "outbox_events"
    id: Mapped[UUID] = mapped_column(primary_key=True, server_default="gen_random_uuid()")
    event_type: Mapped[str] = mapped_column(String(100))
    aggregate_type: Mapped[str] = mapped_column(String(50))
    aggregate_id: Mapped[UUID]
    organization_id: Mapped[UUID | None]
    payload: Mapped[dict] = mapped_column(JSONB, server_default="{}")
    created_at: Mapped[dt.datetime] = mapped_column(_ts, server_default="clock_timestamp()")
    available_at: Mapped[dt.datetime] = mapped_column(_ts, server_default="clock_timestamp()")
    dispatched_at: Mapped[dt.datetime | None] = mapped_column(_ts)
    attempts: Mapped[int] = mapped_column(Integer, server_default="0")
    last_error: Mapped[str | None] = mapped_column(Text)

