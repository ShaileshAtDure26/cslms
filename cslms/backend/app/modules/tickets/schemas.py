"""Audience-specific DTOs.

* Inputs use ``extra="forbid"``: unknown or server-owned fields such as
  ``status``, ``organization_id`` (for customers), ``is_internal``, ``key``
  or ``reporter_id`` are rejected with 422 (SEC-08 / SEC-T08).
* Customer outputs are explicit ALLOW-lists (PORT-06, AUTH-04): story points,
  risk scores, SCM data, internal notes, assignee identity are never present.
"""

from __future__ import annotations

import datetime as dt
import re
from decimal import Decimal
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.core.sanitize import clean_text
from app.models import Priority, Severity, Status, WorkItemType


class _In(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


def _clean(v: str | None) -> str | None:
    return None if v is None else clean_text(v)


_LABEL_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,39}$")


def _labels(v: list[str]) -> list[str]:
    """Labels are lower-case slugs (1-40 chars), de-duplicated, order kept."""
    out: list[str] = []
    for raw in v:
        lab = raw.strip().lower().replace(" ", "-")
        if not _LABEL_RE.match(lab):
            raise ValueError(f"Invalid label {raw!r}: use letters, digits, '.', '_' or '-' (max 40)")
        if lab not in out:
            out.append(lab)
    return out


def _labels_opt(v: list[str] | None) -> list[str] | None:
    return None if v is None else _labels(v)


Title = Field(min_length=1, max_length=255)
LongText = Field(default="", max_length=50_000)
CustomerType = Literal["request", "defect", "enhancement", "incident"]


class TicketCreateCustomer(_In):
    project_id: UUID
    type: CustomerType = "request"
    title: str = Title
    description: str = LongText
    component_id: UUID | None = None
    environment_details: str = Field(default="", max_length=10_000)
    business_impact: str = Field(default="", max_length=10_000)
    custom_fields: dict[str, Any] = Field(default_factory=dict, max_length=100)   # Phase 7.1, by field key

    _c = field_validator("title", "description", "environment_details", "business_impact")(_clean)

    @field_validator("title")
    @classmethod
    def _non_blank(cls, v: str) -> str:
        if not v:
            raise ValueError("title must not be blank")
        return v


class TicketCreateStaff(TicketCreateCustomer):
    type: WorkItemType = WorkItemType.request  # type: ignore[assignment]
    organization_id: UUID | None = None   # customer tenant; None = internal work item
    parent_id: UUID | None = None
    severity: Severity | None = None
    priority: Priority | None = None
    story_points: Decimal | None = Field(default=None, ge=0, le=1000)
    labels: list[str] = Field(default_factory=list, max_length=20)
    sprint_id: UUID | None = None
    assignee_id: UUID | None = None

    _l = field_validator("labels")(_labels)


class TicketUpdateCustomer(_In):
    version: int
    title: str | None = Field(default=None, min_length=1, max_length=255)
    description: str | None = Field(default=None, max_length=50_000)
    environment_details: str | None = Field(default=None, max_length=10_000)
    business_impact: str | None = Field(default=None, max_length=10_000)

    _c = field_validator("title", "description", "environment_details", "business_impact")(_clean)


class TicketUpdateStaff(TicketUpdateCustomer):
    severity: Severity | None = None
    priority: Priority | None = None
    assignee_id: UUID | None = None
    component_id: UUID | None = None
    parent_id: UUID | None = None
    sprint_id: UUID | None = None
    story_points: Decimal | None = Field(default=None, ge=0, le=1000)
    fix_version: str | None = Field(default=None, max_length=50)
    is_breaking_change: bool | None = None
    customer_resolution_summary: str | None = Field(default=None, max_length=10_000)
    labels: list[str] | None = Field(default=None, max_length=20)

    _c2 = field_validator("customer_resolution_summary")(_clean)
    _l = field_validator("labels")(_labels_opt)


class TransitionRequest(_In):
    to_status: Status
    reason: str | None = Field(default=None, max_length=10_000)
    # Transition-specific fields (applied only where the FSM allows, see workflow.service)
    severity: Severity | None = None
    priority: Priority | None = None
    assignee_id: UUID | None = None
    canonical_ticket_id: UUID | None = None
    blocked_reason_code: str | None = Field(default=None, max_length=50)
    fix_version: str | None = Field(default=None, max_length=50)
    resolution_code: str | None = Field(default=None, max_length=50)
    customer_resolution_summary: str | None = Field(default=None, max_length=10_000)
    target_environment_id: UUID | None = None

    _c = field_validator("reason", "customer_resolution_summary")(_clean)


class SearchRequest(_In):
    q: str | None = Field(default=None, max_length=200)
    status: list[Status] | None = None        # staff only (internal workflow states)
    stage: list[str] | None = Field(default=None, max_length=16)   # customer-safe stage labels (PORT-04)
    type: list[WorkItemType] | None = None
    project_id: UUID | None = None
    organization_id: UUID | None = None      # staff only; ignored for customers
    assignee_id: UUID | None = None
    severity: list[Severity] | None = None
    priority: list[Priority] | None = None
    created_from: dt.datetime | None = None
    created_to: dt.datetime | None = None
    labels: list[str] | None = Field(default=None, max_length=10)   # staff only; all must match
    parent_id: UUID | None = None
    sprint_id: UUID | None = None
    fields: dict[str, str] | None = Field(default=None, max_length=5)   # custom field key -> value (Phase 7.1)
    limit: int = Field(default=25, ge=1, le=100)    # REP-06
    cursor: str | None = Field(default=None, max_length=200)


class CommentCreateCustomer(_In):
    content: str = Field(min_length=1, max_length=50_000)
    _c = field_validator("content")(_clean)


class CommentCreateStaff(CommentCreateCustomer):
    # COM-02: staff must state the audience explicitly; there is no default.
    audience: Literal["public", "internal"]
    mentions: list[UUID] = Field(default_factory=list, max_length=20)   # staff only; notified + made watchers


# ----------------------------------------------------------------- outputs --

class _Out(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class CustomerTicketOut(_Out):
    id: UUID
    key: str
    type: WorkItemType
    title: str
    description: str
    stage: str
    priority: Priority | None
    component_id: UUID | None
    environment_details: str
    business_impact: str
    resolution_summary: str
    duplicate_of_key: str | None = None
    can_reopen: bool = False
    version: int
    created_at: dt.datetime
    updated_at: dt.datetime


class StaffTicketOut(_Out):
    id: UUID
    key: str
    organization_id: UUID
    project_id: UUID
    parent_id: UUID | None
    reporter_id: UUID
    assignee_id: UUID | None
    component_id: UUID | None
    type: WorkItemType
    status: Status
    customer_stage: str = ""
    status_labels: dict[str, str] = {}      # project's staff-facing status names (Phase 7.2)
    severity: Severity | None
    priority: Priority | None
    title: str
    description: str
    environment_details: str
    business_impact: str
    arch_risk_score: int
    is_breaking_change: bool
    story_points: Decimal | None
    sprint_id: UUID | None = None
    labels: list[str] = []
    backlog_rank: float | None = None
    resolution_code: str | None
    fix_version: str | None
    customer_resolution_summary: str
    status_reason: str | None
    blocked_reason_code: str | None
    canonical_ticket_id: UUID | None
    sla_due_at: dt.datetime | None
    resolved_at: dt.datetime | None
    closed_at: dt.datetime | None
    version: int
    created_at: dt.datetime
    updated_at: dt.datetime
    allowed_transitions: list[Status] = []


class TicketPage(BaseModel):
    items: list[CustomerTicketOut] | list[StaffTicketOut]
    next_cursor: str | None
    facets: dict[str, dict[str, int]] | None = None


class CustomerCommentOut(BaseModel):
    id: UUID
    content: str
    author_name: str
    created_at: dt.datetime


class StaffCommentOut(BaseModel):
    id: UUID
    content: str
    author_id: UUID
    author_name: str
    audience: Literal["public", "internal"]
    created_at: dt.datetime


class TransitionOut(BaseModel):
    id: UUID
    from_status: Status | None
    to_status: Status
    actor_id: UUID
    reason: str | None
    created_at: dt.datetime
