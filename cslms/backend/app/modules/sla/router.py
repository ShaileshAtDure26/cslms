"""/api/v1/sla — calendars, holidays, policies (sla.manage) and per-ticket clock view."""

from __future__ import annotations

import datetime as dt
import json
from typing import Literal
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import APIRouter, status
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from app.core.audit import audit
from app.core.db import elevated
from app.core.errors import Conflict, NotFound
from app.core.principal import Ctx, utcnow
from app.modules.sla import service as sla
from app.modules.sla.calendar import BusinessCalendar
from app.modules.tickets import service as tickets

router = APIRouter(prefix="/api/v1/sla", tags=["sla"])
ticket_sla = APIRouter(prefix="/api/v1/tickets", tags=["sla"])


class _In(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class CalendarIn(_In):
    name: str = Field(min_length=1, max_length=100)
    timezone: str = Field(max_length=64)
    working_hours: dict[Literal["mon", "tue", "wed", "thu", "fri", "sat", "sun"], list[tuple[str, str]]]

    @field_validator("timezone")
    @classmethod
    def _tz(cls, v: str) -> str:
        try:
            ZoneInfo(v)
        except (ZoneInfoNotFoundError, ValueError):
            raise ValueError("unknown IANA timezone") from None
        return v

    @model_validator(mode="after")
    def _valid(self) -> CalendarIn:
        try:
            BusinessCalendar.from_config(self.timezone, {k: [list(w) for w in v] for k, v in self.working_hours.items()})
        except ValueError as e:
            raise ValueError(str(e)) from None
        return self


class HolidayIn(_In):
    day: dt.date
    name: str = Field(min_length=1, max_length=100)


class PolicyIn(_In):
    name: str = Field(min_length=1, max_length=100)
    tenant_tier: Literal["basic", "standard", "premium", "enterprise"]
    priority: Literal["p1", "p2", "p3", "p4"]
    component_id: UUID | None = None
    first_response_minutes: int = Field(gt=0, le=525_600)
    resolution_minutes: int = Field(gt=0, le=5_256_000)
    calendar_id: UUID | None = None

    @model_validator(mode="after")
    def _order(self) -> PolicyIn:
        if self.resolution_minutes < self.first_response_minutes:
            raise ValueError("resolution target must not be shorter than first response")
        return self


class OrgCalendarIn(_In):
    calendar_id: UUID | None


@router.post("/calendars", status_code=status.HTTP_201_CREATED)
async def create_calendar(ctx: Ctx, body: CalendarIn):
    ctx.principal.require("sla.manage")
    try:
        cid = (await ctx.db.execute(text(
            "INSERT INTO business_calendars (name, timezone, working_hours) VALUES (:n, :tz, CAST(:wh AS jsonb)) "
            "RETURNING id"), {"n": body.name, "tz": body.timezone,
                              "wh": json.dumps({k: [list(w) for w in v] for k, v in body.working_hours.items()})}
        )).scalar_one()
    except IntegrityError:
        raise Conflict("Calendar name already exists") from None
    await audit(ctx.db, actor_id=ctx.principal.user_id, actor_kind="staff", action="sla.calendar.create",
                entity_type="business_calendar", entity_id=cid, organization_id=None,
                after=body.model_dump(mode="json"), ip=ctx.ip)
    return {"id": cid, **body.model_dump(mode="json")}


@router.get("/calendars")
async def list_calendars(ctx: Ctx):
    ctx.principal.require("sla.manage")
    rows = (await ctx.db.execute(text("SELECT id, name, timezone, working_hours FROM business_calendars "
                                      "ORDER BY name"))).mappings()
    return [dict(r) for r in rows]


@router.post("/calendars/{calendar_id}/holidays", status_code=status.HTTP_201_CREATED)
async def add_holiday(ctx: Ctx, calendar_id: UUID, body: HolidayIn):
    ctx.principal.require("sla.manage")
    try:
        await ctx.db.execute(text("INSERT INTO calendar_holidays (calendar_id, day, name) VALUES (:c, :d, :n)"),
                             {"c": calendar_id, "d": body.day, "n": body.name})
    except IntegrityError:
        raise Conflict("Holiday exists or calendar not found") from None
    return {"calendar_id": calendar_id, **body.model_dump(mode="json")}


@router.post("/policies", status_code=status.HTTP_201_CREATED)
async def create_policy(ctx: Ctx, body: PolicyIn):
    ctx.principal.require("sla.manage")
    try:
        pid = (await ctx.db.execute(text("""
            INSERT INTO sla_policies (name, tenant_tier, priority, component_id, first_response_minutes,
                                      resolution_minutes, calendar_id)
            VALUES (:name, :tier, CAST(:pri AS priority_level), :comp, :fr, :res, :cal) RETURNING id"""),
            {"name": body.name, "tier": body.tenant_tier, "pri": body.priority, "comp": body.component_id,
             "fr": body.first_response_minutes, "res": body.resolution_minutes, "cal": body.calendar_id})).scalar_one()
    except IntegrityError:
        raise Conflict("An active policy already exists for this tier/priority/component") from None
    await audit(ctx.db, actor_id=ctx.principal.user_id, actor_kind="staff", action="sla.policy.create",
                entity_type="sla_policy", entity_id=pid, organization_id=None,
                after=body.model_dump(mode="json"), ip=ctx.ip)
    return {"id": pid, **body.model_dump(mode="json")}


@router.get("/policies")
async def list_policies(ctx: Ctx):
    ctx.principal.require("sla.manage")
    rows = (await ctx.db.execute(text("""
        SELECT id, name, tenant_tier, priority::text AS priority, component_id, first_response_minutes,
               resolution_minutes, calendar_id, is_active FROM sla_policies ORDER BY tenant_tier, priority"""))).mappings()
    return [dict(r) for r in rows]


@router.put("/organizations/{org_id}/calendar", status_code=204, response_model=None)
async def set_org_calendar(ctx: Ctx, org_id: UUID, body: OrgCalendarIn) -> None:
    ctx.principal.require("sla.manage")
    res = await ctx.db.execute(text("UPDATE organizations SET business_calendar_id = :c WHERE id = :o RETURNING id"),
                               {"c": body.calendar_id, "o": org_id})
    if res.first() is None:
        raise NotFound()


@ticket_sla.get("/{ref}/sla", summary="SLA clocks for a ticket (staff: full; customer manager: due/met only)")
async def ticket_clocks(ctx: Ctx, ref: str):
    t = await tickets.resolve(ctx, ref)
    p = ctx.principal
    if p.is_customer:
        p.require("report.read", org_id=t.organization_id, hide=True)
    else:
        p.require("ticket.read_internal", org_id=t.organization_id, project_id=t.project_id)
    async with elevated(ctx.db):
        view = await sla.clock_view(ctx.db, t.id, utcnow())
    if p.is_customer:
        view = [{"kind": v["kind"], "due_at": v["due_at"], "paused": v["paused"],
                 "met": v["status"] in ("met", "breached_met") and v["breached_at"] is None,
                 "breached": v["breached_at"] is not None} for v in view]
    return view

