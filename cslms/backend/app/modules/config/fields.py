"""Phase 7.1 — custom fields per project.

Definitions are managed by project administrators (``project.manage``), archived instead of deleted, and their
type and key never change once created (values stay interpretable and audit entries stay meaningful).
Values live in ``ticket_field_values``; internal values are hidden from customers by RLS (same rule as
internal comments, SEC-T06) and by explicit filters here (defence in depth). Every change is audited.
"""

from __future__ import annotations

import datetime as dt
import json
import math
import uuid
from typing import Any, Literal

from fastapi import APIRouter, Query
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import text

from app.core.audit import audit
from app.core.db import elevated
from app.core.errors import Conflict, Forbidden, NotFound, Unprocessable
from app.core.principal import Ctx, RequestContext
from app.core.sanitize import clean_text
from app.models import Status, Ticket, WorkItemType

router = APIRouter(prefix="/api/v1", tags=["configuration"])

FieldType = Literal["text", "long_text", "number", "date", "select", "multi_select", "checkbox", "url", "user"]
_CHOICE_TYPES = {"select", "multi_select"}
CUSTOMER_EDITABLE_STATES = {Status.new, Status.waiting_for_reporter}
_COLS = ("id, project_id, key, label, help_text, field_type, options, applies_to, required_on_create, "
         "audience, customer_editable, position, is_active")


def _options(v: list[str]) -> list[str]:
    out = [clean_text(o).strip() for o in v]
    if any(not o or len(o) > 80 for o in out):
        raise ValueError("each option must be 1-80 characters")
    if len({o.lower() for o in out}) != len(out):
        raise ValueError("options must be unique")
    return out


class FieldIn(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    key: str = Field(pattern=r"^[a-z][a-z0-9_]{1,39}$")
    label: str = Field(min_length=1, max_length=80)
    help_text: str = Field(default="", max_length=300)
    field_type: FieldType
    options: list[str] = Field(default_factory=list, max_length=100)
    applies_to: list[WorkItemType] = Field(default_factory=list)
    required_on_create: bool = False
    audience: Literal["internal", "customer"] = "internal"
    customer_editable: bool = False
    position: int = Field(default=0, ge=0, le=10_000)

    _o = field_validator("options")(_options)


class FieldPatch(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    label: str | None = Field(default=None, min_length=1, max_length=80)
    help_text: str | None = Field(default=None, max_length=300)
    options: list[str] | None = Field(default=None, max_length=100)
    applies_to: list[WorkItemType] | None = None
    required_on_create: bool | None = None
    audience: Literal["internal", "customer"] | None = None
    customer_editable: bool | None = None
    position: int | None = Field(default=None, ge=0, le=10_000)
    is_active: bool | None = None
    confirm_expose: bool = False      # making an internal field customer-visible exposes existing values

    @field_validator("options")
    @classmethod
    def _o(cls, v: list[str] | None) -> list[str] | None:
        return None if v is None else _options(v)


class ValuesIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    values: dict[str, Any] = Field(max_length=100)


def _row(r: Any) -> dict[str, Any]:
    d = dict(r)
    d["id"], d["project_id"] = str(d["id"]), str(d["project_id"])
    d["options"] = d["options"] if isinstance(d["options"], list) else json.loads(d["options"])
    d["applies_to"] = list(d["applies_to"] or [])
    return d


def _check_shape(field_type: str, options: list[str], audience: str, customer_editable: bool) -> None:
    if field_type in _CHOICE_TYPES and not options:
        raise Unprocessable("Select fields need at least one option")
    if field_type not in _CHOICE_TYPES and options:
        raise Unprocessable("Only select fields have options")
    if customer_editable and audience != "customer":
        raise Unprocessable("Only customer-visible fields can be customer-editable")
    if field_type == "user" and audience == "customer":
        raise Unprocessable("Staff-user fields are internal (customers cannot see staff accounts)")


async def _project(ctx: RequestContext, project_id: uuid.UUID) -> None:
    ok = (await ctx.db.execute(text("SELECT 1 FROM projects WHERE id = :p"), {"p": project_id})).first()
    if ok is None:
        raise NotFound()


def _manage(ctx: RequestContext, project_id: uuid.UUID) -> None:
    if not ctx.principal.is_staff:
        raise NotFound()
    ctx.principal.require("project.manage", project_id=project_id)


async def definitions(db: Any, project_id: uuid.UUID, *, item_type: str | None = None,
                      include_inactive: bool = False) -> list[dict[str, Any]]:
    """Definitions visible to the current DB context (RLS limits customers to their customer-visible ones)."""
    rows = (await db.execute(text(
        f"SELECT {_COLS} FROM custom_field_defs WHERE project_id = :p"  # noqa: S608 — constant columns / validated model keys, values bound
        + ("" if include_inactive else " AND is_active")
        + " ORDER BY position, label"), {"p": project_id})).mappings().all()
    out = [_row(r) for r in rows]
    if item_type:
        out = [d for d in out if not d["applies_to"] or item_type in d["applies_to"]]
    return out


# ------------------------------------------------------------------ validation of values

async def normalise(db: Any, d: dict[str, Any], raw: Any) -> Any:
    """Return the stored JSON value, or None for 'empty' (the value is removed)."""
    ft, label = d["field_type"], d["label"]
    if raw is None or raw == "" or raw == []:
        return None
    if ft in ("text", "long_text"):
        if not isinstance(raw, str):
            raise Unprocessable(f"{label}: text expected")
        v = clean_text(raw).strip()
        limit = 500 if ft == "text" else 10_000
        if len(v) > limit:
            raise Unprocessable(f"{label}: at most {limit} characters")
        return v or None
    if ft == "number":
        if isinstance(raw, bool):
            raise Unprocessable(f"{label}: number expected")
        try:
            n = float(raw) if isinstance(raw, str) else raw
        except ValueError:
            raise Unprocessable(f"{label}: number expected") from None
        if not isinstance(n, (int, float)) or not math.isfinite(n) or abs(n) > 1e15:
            raise Unprocessable(f"{label}: number expected")
        return int(n) if float(n).is_integer() else n
    if ft == "date":
        try:
            return dt.date.fromisoformat(str(raw)).isoformat()
        except ValueError:
            raise Unprocessable(f"{label}: date expected (YYYY-MM-DD)") from None
    if ft == "select":
        if raw not in d["options"]:
            raise Unprocessable(f"{label}: choose one of the listed options")
        return raw
    if ft == "multi_select":
        if not isinstance(raw, list) or any(x not in d["options"] for x in raw):
            raise Unprocessable(f"{label}: choose from the listed options")
        return [o for o in d["options"] if o in raw]          # canonical order, no duplicates
    if ft == "checkbox":
        if not isinstance(raw, bool):
            raise Unprocessable(f"{label}: true or false expected")
        return raw
    if ft == "url":
        v = str(raw).strip()
        if not v.lower().startswith("https://") or len(v) > 2000 or any(c.isspace() for c in v):
            raise Unprocessable(f"{label}: an https:// link is required")
        return v
    if ft == "user":
        try:
            uid = uuid.UUID(str(raw))
        except ValueError:
            raise Unprocessable(f"{label}: unknown user") from None
        u = (await db.execute(text("SELECT kind::text AS kind, status::text AS status FROM users WHERE id = :u"),
                              {"u": uid})).mappings().first()
        if u is None or u["kind"] != "staff" or u["status"] != "active":
            raise Unprocessable(f"{label}: must be an active staff user")
        return str(uid)
    raise Unprocessable(f"{label}: unsupported field type")     # pragma: no cover


def _filled(d: dict[str, Any], v: Any) -> bool:
    return v is True if d["field_type"] == "checkbox" else v is not None


async def current_values(db: Any, ticket_id: uuid.UUID) -> dict[str, Any]:
    """field_id -> value for the rows visible in the current DB context."""
    rows = (await db.execute(text("SELECT field_id, value FROM ticket_field_values WHERE ticket_id = :t"),
                             {"t": ticket_id})).all()
    return {str(f): v for f, v in rows}                    # JSONB arrives decoded from the driver


async def apply_values(ctx: RequestContext, t: Ticket, values: dict[str, Any], *, on_create: bool = False,
                       enforce_required: bool = True) -> dict[str, Any]:
    """Validate and store values (keys = field keys). Returns {key: new value} of what changed."""
    p = ctx.principal
    defs = await definitions(ctx.db, t.project_id, item_type=t.type.value)
    by_key = {d["key"]: d for d in defs}
    unknown = [k for k in values if k not in by_key]
    if unknown:
        raise Unprocessable(f"Unknown field(s) for this item: {', '.join(sorted(unknown))}")
    if p.is_customer:
        locked = [by_key[k]["label"] for k in values if not by_key[k]["customer_editable"]]
        if locked:
            raise Forbidden(f"These fields can only be changed by the support team: {', '.join(locked)}")
    before = await current_values(ctx.db, t.id)
    changes: dict[str, Any] = {}
    old: dict[str, Any] = {}
    for k, raw in values.items():
        d = by_key[k]
        v = await normalise(ctx.db, d, raw)
        prev = before.get(d["id"])
        if v == prev:
            continue
        if v is None:
            await ctx.db.execute(text("DELETE FROM ticket_field_values WHERE ticket_id = :t AND field_id = :f"),
                                 {"t": t.id, "f": d["id"]})
        else:
            await ctx.db.execute(text("""
                INSERT INTO ticket_field_values (ticket_id, field_id, organization_id, is_internal, value, updated_by)
                VALUES (:t, :f, :o, :i, CAST(:v AS JSONB), :u)
                ON CONFLICT (ticket_id, field_id) DO UPDATE
                   SET value = EXCLUDED.value, updated_by = EXCLUDED.updated_by, updated_at = clock_timestamp()"""),
                {"t": t.id, "f": d["id"], "o": t.organization_id, "i": d["audience"] == "internal",
                 "v": json.dumps(v), "u": p.user_id})
        changes[k], old[k] = v, prev
    if on_create and enforce_required:
        mine = [d for d in defs if d["required_on_create"] and (p.is_staff or d["customer_editable"])]
        missing = [d["label"] for d in mine if not _filled(d, changes.get(d["key"]))]
        if missing:
            raise Unprocessable(f"Required: {', '.join(missing)}")
    if changes:
        await audit(ctx.db, actor_id=p.user_id, actor_kind=p.kind, action="ticket.fields", entity_type="ticket",
                    entity_id=t.id, organization_id=t.organization_id, before=old, after=changes, ip=ctx.ip)
    return changes


async def missing_fields(db: Any, t: Ticket, keys: list[str]) -> list[str]:
    """Labels of the given fields that have no value on the item (read with platform rights: guards must
    see internal values even when a customer performs the transition)."""
    if not keys:
        return []
    async with elevated(db):
        defs = {d["key"]: d for d in await definitions(db, t.project_id, include_inactive=True)}
        have = await current_values(db, t.id)
    return [defs[k]["label"] if k in defs else k for k in keys
            if not (k in defs and _filled(defs[k], have.get(defs[k]["id"])))]


# ------------------------------------------------------------------ definitions API

@router.get("/projects/{project_id}/fields")
async def list_fields(ctx: Ctx, project_id: uuid.UUID, item_type: WorkItemType | None = None,
                      include_inactive: bool = Query(default=False)):
    if ctx.principal.is_customer:
        include_inactive = False                 # RLS also limits customers to active customer-visible fields
    return await definitions(ctx.db, project_id, item_type=item_type.value if item_type else None,
                             include_inactive=include_inactive)


@router.post("/projects/{project_id}/fields", status_code=201)
async def create_field(ctx: Ctx, project_id: uuid.UUID, body: FieldIn):
    _manage(ctx, project_id)
    await _project(ctx, project_id)
    _check_shape(body.field_type, body.options, body.audience, body.customer_editable)
    exists = (await ctx.db.execute(text("SELECT 1 FROM custom_field_defs WHERE project_id = :p AND key = :k"),
                                   {"p": project_id, "k": body.key})).first()
    if exists:
        raise Conflict("A field with this key already exists in the project (archived fields keep their key)")
    fid = uuid.uuid4()
    await ctx.db.execute(text("""
        INSERT INTO custom_field_defs (id, project_id, key, label, help_text, field_type, options, applies_to,
               required_on_create, audience, customer_editable, position, created_by)
        VALUES (:id, :p, :k, :l, :h, :ft, CAST(:o AS JSONB), :a, :r, :aud, :ce, :pos, :u)"""),
        {"id": fid, "p": project_id, "k": body.key, "l": clean_text(body.label), "h": clean_text(body.help_text),
         "ft": body.field_type, "o": json.dumps(body.options), "a": [t.value for t in body.applies_to],
         "r": body.required_on_create, "aud": body.audience, "ce": body.customer_editable, "pos": body.position,
         "u": ctx.principal.user_id})
    out = body.model_dump(mode="json")
    await audit(ctx.db, actor_id=ctx.principal.user_id, actor_kind="staff", action="field.create",
                entity_type="custom_field", entity_id=fid, organization_id=None, after=out, ip=ctx.ip)
    return {"id": str(fid), **out, "project_id": str(project_id), "is_active": True}


@router.patch("/fields/{field_id}")
async def patch_field(ctx: Ctx, field_id: uuid.UUID, body: FieldPatch):
    if not ctx.principal.is_staff:
        raise NotFound()
    r = (await ctx.db.execute(text(f"SELECT {_COLS} FROM custom_field_defs WHERE id = :f FOR UPDATE"),  # noqa: S608 — constant columns / validated model keys, values bound
                              {"f": field_id})).mappings().first()
    if r is None:
        raise NotFound()
    d = _row(r)
    _manage(ctx, uuid.UUID(d["project_id"]))
    ch = body.model_dump(exclude_unset=True, exclude={"confirm_expose"}, mode="json")
    new = {**d, **ch}
    _check_shape(new["field_type"], new["options"], new["audience"], new["customer_editable"])
    if "options" in ch:
        removed = [o for o in d["options"] if o not in ch["options"]]
        for o in removed:
            used = (await ctx.db.execute(text("""
                SELECT count(*) FROM ticket_field_values
                 WHERE field_id = :f AND (value = to_jsonb(CAST(:o AS TEXT)) OR value @> jsonb_build_array(CAST(:o AS TEXT)))"""),
                {"f": field_id, "o": o})).scalar_one()
            if used:
                raise Conflict(f"Option '{o}' is used by {used} item(s); it cannot be removed")
    if ch.get("is_active") is False:
        from app.modules.config.workflow_rules import fields_required_by_rules
        if d["key"] in await fields_required_by_rules(ctx.db, uuid.UUID(d["project_id"])):
            raise Conflict("The project's workflow rules require this field; remove it from the rules first")
    if ch.get("audience") == "customer" and d["audience"] == "internal":
        n = (await ctx.db.execute(text("SELECT count(*) FROM ticket_field_values WHERE field_id = :f"),
                                  {"f": field_id})).scalar_one()
        if n and not body.confirm_expose:
            raise Conflict(f"{n} existing value(s) would become visible to customers; confirm to proceed",
                           errors=[{"values": n}])
    if not ch:
        return d
    sets = []
    params: dict[str, Any] = {"f": field_id}
    for k, v in ch.items():
        if k == "options":
            sets.append("options = CAST(:options AS JSONB)")
            params["options"] = json.dumps(v)
        else:
            sets.append(f"{k} = :{k}")
            params[k] = clean_text(v) if k in ("label", "help_text") else v
    await ctx.db.execute(text(f"UPDATE custom_field_defs SET {', '.join(sets)}, updated_at = clock_timestamp() "  # noqa: S608 — constant columns / validated model keys, values bound
                              "WHERE id = :f"), params)
    if "audience" in ch and ch["audience"] != d["audience"]:
        await ctx.db.execute(text("UPDATE ticket_field_values SET is_internal = :i WHERE field_id = :f"),
                             {"i": ch["audience"] == "internal", "f": field_id})
    await audit(ctx.db, actor_id=ctx.principal.user_id, actor_kind="staff", action="field.update",
                entity_type="custom_field", entity_id=field_id, organization_id=None,
                before={k: d[k] for k in ch}, after=ch, ip=ctx.ip)
    return new


# ------------------------------------------------------------------ values API

async def item_fields(ctx: RequestContext, t: Ticket) -> list[dict[str, Any]]:
    defs = await definitions(ctx.db, t.project_id, item_type=t.type.value, include_inactive=True)
    vals = await current_values(ctx.db, t.id)
    out = []
    for d in defs:
        if ctx.principal.is_customer and d["audience"] != "customer":
            continue                                           # defence in depth on top of RLS
        v = vals.get(d["id"])
        if not d["is_active"] and v is None:
            continue                                           # archived and unused on this item
        out.append({**{k: d[k] for k in ("id", "key", "label", "help_text", "field_type", "options", "audience",
                                         "customer_editable", "required_on_create", "is_active")}, "value": v})
    return out


@router.get("/tickets/{ref}/fields")
async def get_item_fields(ctx: Ctx, ref: str):
    from app.modules.tickets import service as tickets
    t = await tickets.resolve(ctx, ref)
    return await item_fields(ctx, t)


@router.put("/tickets/{ref}/fields")
async def put_item_fields(ctx: Ctx, ref: str, body: ValuesIn):
    from app.modules.tickets import service as tickets
    p = ctx.principal
    t = await tickets.resolve(ctx, ref, for_update=True)
    if p.is_customer:
        if t.reporter_id != p.user_id or t.status not in CUSTOMER_EDITABLE_STATES:
            raise Forbidden("This request can no longer be edited")
    else:
        p.require("ticket.update", org_id=t.organization_id, project_id=t.project_id)
    await apply_values(ctx, t, body.values)
    return await item_fields(ctx, t)


def search_condition(filters: dict[str, str], idx_offset: int = 0) -> tuple[str, dict[str, Any]]:
    """SQL (AND of EXISTS) for Search: text fields match by substring, others exactly; multi-select
    matches when the option is among the chosen ones. Runs under the caller's RLS."""
    parts, params = [], {}
    for i, (k, v) in enumerate(filters.items(), start=idx_offset):
        parts.append(f"""EXISTS (SELECT 1 FROM ticket_field_values v JOIN custom_field_defs d ON d.id = v.field_id
              WHERE v.ticket_id = tickets.id AND d.key = :cfk{i} AND CASE
                WHEN d.field_type IN ('text', 'long_text', 'url') THEN v.value_text ILIKE :cfl{i}
                WHEN d.field_type = 'multi_select' THEN v.value @> jsonb_build_array(CAST(:cfv{i} AS TEXT))
                ELSE lower(v.value_text) = lower(CAST(:cfv{i} AS TEXT)) END)""")  # noqa: S608 — only bind-parameter names are formatted
        esc = v.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        params.update({f"cfk{i}": k, f"cfv{i}": v, f"cfl{i}": f"%{esc}%"})
    return " AND ".join(parts), params

