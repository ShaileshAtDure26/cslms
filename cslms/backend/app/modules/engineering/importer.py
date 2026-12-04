"""Phase 8.6 — import work items from CSV or a Jira CSV export.

* Always try ``dry_run=true`` first: the response shows counts, a preview and per-row errors; nothing
  is written. The real run is idempotent: a source key already imported into the project is skipped.
* Imported items get new CSLMS keys; the original key is recorded (import_records) and written at the
  end of the description. Their status is set directly from the source (historic data cannot pass the
  live workflow gates) and the history says so: "imported (source status: Done)". Every item is audited.
* Comments become internal notes (their authors are not CSLMS users); attachment links from Jira are
  listed in the description, because Jira only exports authenticated URLs.
* Who: engineering leads (dev.manage) for internal work; platform administrators (project.manage) also
  into a customer organisation, which must subscribe to the project.
"""

from __future__ import annotations

import csv
import io
import json
import uuid
from decimal import Decimal, InvalidOperation
from typing import Any

from fastapi import APIRouter, File, Form, UploadFile
from sqlalchemy import select, text

from app.core.audit import audit
from app.core.db import elevated
from app.core.errors import Forbidden, NotFound, Unprocessable
from app.core.principal import Ctx, utcnow
from app.core.sanitize import clean_text
from app.models import INTERNAL_TYPES, Organization, OrgKind, Project, Status, Ticket, WorkItemType
from app.modules.sla import service as sla
from app.modules.tickets.hierarchy import ALLOWED_PARENTS
from app.modules.tickets.schemas import _labels
from app.modules.tickets.service import allocate_key
from app.modules.workflow.service import record_transition

router = APIRouter(prefix="/api/v1", tags=["import"])

MAX_ROWS, MAX_BYTES = 5000, 10 * 1024 * 1024
FIELDS = ["title", "description", "type", "priority", "status", "labels", "external_key", "parent_key",
          "story_points", "comments"]
JIRA_MAPPING = {"title": "Summary", "description": "Description", "type": "Issue Type", "priority": "Priority",
                "status": "Status", "labels": "Labels", "external_key": "Issue id", "parent_key": "Parent id",
                "story_points": ["Custom field (Story Points)", "Custom field (Story point estimate)"],
                "comments": "Comment", "_display_key": "Issue key", "_attachments": "Attachment"}

TYPE_MAP = {"epic": "epic", "story": "story", "user story": "story", "task": "task", "sub-task": "subtask",
            "subtask": "subtask", "bug": "defect", "defect": "defect", "improvement": "enhancement",
            "new feature": "enhancement", "enhancement": "enhancement", "incident": "incident",
            "service request": "request", "request": "request"}
PRIORITY_MAP = {"highest": "p1", "blocker": "p1", "critical": "p1", "p1": "p1", "high": "p2", "major": "p2", "p2": "p2",
                "medium": "p3", "normal": "p3", "p3": "p3", "low": "p4", "lowest": "p4", "minor": "p4",
                "trivial": "p4", "p4": "p4"}
DONE = {"done", "closed", "resolved", "released", "complete", "completed"}
REJECTED = {"rejected", "won't do", "wont do", "won't fix", "cancelled", "canceled", "declined", "invalid"}
IN_PROGRESS = {"in progress", "in review", "in development", "code review", "in testing", "review"}


def map_status(raw: str, internal: bool) -> Status:
    s = raw.strip().lower()
    if s in Status.__members__:
        return Status(s)
    if s in DONE:
        return Status.closed
    if s in REJECTED:
        return Status.rejected
    if s in IN_PROGRESS:
        return Status.in_progress
    if s == "blocked":
        return Status.blocked
    return Status.triaged if internal else Status.new


def _read(content: bytes) -> tuple[list[str], list[list[str]]]:
    try:
        text_ = content.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise Unprocessable("The file must be UTF-8 encoded CSV") from None
    rows = list(csv.reader(io.StringIO(text_)))
    if not rows:
        raise Unprocessable("The file is empty")
    header = [h.strip() for h in rows[0]]
    body = [r for r in rows[1:] if any(c.strip() for c in r)]
    if len(body) > MAX_ROWS:
        raise Unprocessable(f"At most {MAX_ROWS} rows per import; split the file")
    return header, body


def _values(header: list[str], row: list[str], col: str | list[str] | None) -> list[str]:
    """All non-empty cells of a (possibly repeated) column: Jira repeats Labels / Comment / Attachment."""
    if not col:
        return []
    names = col if isinstance(col, list) else [col]
    return [row[i].strip() for i, h in enumerate(header) if h in names and i < len(row) and row[i].strip()]


def _first(header, row, col) -> str:
    v = _values(header, row, col)
    return v[0] if v else ""


def normalise(header: list[str], row: list[str], mapping: dict[str, Any], internal: bool) -> dict[str, Any]:
    title = _first(header, row, mapping.get("title"))
    if not title:
        raise ValueError("missing title")
    raw_type = _first(header, row, mapping.get("type")).lower()
    wtype = TYPE_MAP.get(raw_type, raw_type if raw_type in WorkItemType.__members__ else ("task" if internal else "request"))
    if not internal and WorkItemType(wtype) in INTERNAL_TYPES:
        wtype = "request"                                  # customer organisations only hold customer item types
    raw_pri = _first(header, row, mapping.get("priority")).lower()
    raw_status = _first(header, row, mapping.get("status"))
    labels: list[str] = []
    for cell in _values(header, row, mapping.get("labels")):
        for part in cell.replace(";", ",").split(","):
            slug = "-".join(part.strip().lower().split())
            if slug:
                labels.append(slug[:40])
    try:
        labels = _labels(labels)[:19]
    except ValueError:
        labels = []
    pts_raw = _first(header, row, mapping.get("story_points"))
    try:
        points = Decimal(pts_raw) if pts_raw else None
        if points is not None and not (0 <= points <= 1000):
            points = None
    except InvalidOperation:
        points = None
    ext = _first(header, row, mapping.get("external_key"))
    return {
        "title": clean_text(title)[:255], "description": clean_text(_first(header, row, mapping.get("description")))[:45000],
        "type": wtype, "priority": PRIORITY_MAP.get(raw_pri), "status": map_status(raw_status, internal).value,
        "source_status": raw_status, "labels": labels, "external_key": ext[:100],
        "display_key": _first(header, row, mapping.get("_display_key")) or ext,
        "parent_key": _first(header, row, mapping.get("parent_key"))[:100], "story_points": points,
        "comments": _values(header, row, mapping.get("comments"))[:200],
        "attachments": _values(header, row, mapping.get("_attachments"))[:50],
    }


@router.get("/import/fields", summary="Fields a CSV column can be mapped to, and the Jira preset")
async def import_fields(ctx: Ctx):
    if not ctx.principal.is_staff:
        raise NotFound()
    return {"fields": FIELDS, "jira_mapping": JIRA_MAPPING, "max_rows": MAX_ROWS}


@router.post("/projects/{project_id}/import", summary="Import items from CSV / Jira CSV (dry_run first)")
async def import_items(ctx: Ctx, project_id: uuid.UUID, file: UploadFile = File(...),
                       source: str = Form("csv"), mapping: str = Form("{}"), organization_id: str = Form(""),
                       dry_run: bool = Form(True)):
    p = ctx.principal
    if not p.is_staff:
        raise NotFound()
    if source not in ("csv", "jira"):
        raise Unprocessable("source must be 'csv' or 'jira'")
    project = (await ctx.db.execute(select(Project).where(Project.id == project_id))).scalar_one_or_none()
    if project is None:
        raise NotFound()
    org_id = uuid.UUID(organization_id) if organization_id else p.internal_org_id
    internal = org_id == p.internal_org_id
    if not (p.has("project.manage") or (internal and p.has("dev.manage", project_id=project_id))):
        raise Forbidden("Importing requires the engineering lead role (internal work) or platform administration")
    async with elevated(ctx.db):
        org = (await ctx.db.execute(select(Organization).where(Organization.id == org_id))).scalar_one_or_none()
        if org is None or not org.is_active:
            raise NotFound()
        if org.kind == OrgKind.customer and not (await ctx.db.execute(text(
                "SELECT 1 FROM project_customers WHERE project_id = :p AND organization_id = :o"),
                {"p": project_id, "o": org_id})).first():
            raise Unprocessable(f"{org.name} does not subscribe to {project.key}")
    content = await file.read(MAX_BYTES + 1)
    if len(content) > MAX_BYTES:
        raise Unprocessable("The file is larger than 10 MB")
    header, rows = _read(content)
    if source == "jira":
        # Exports vary (e.g. no Comment column when nothing was commented): keep only columns present.
        m: dict[str, Any] = {}
        for k, v in JIRA_MAPPING.items():
            cols = [c for c in (v if isinstance(v, list) else [v]) if c in header]
            if cols:
                m[k] = cols if isinstance(v, list) else cols[0]
        if "title" not in m:
            raise Unprocessable("This does not look like a Jira export: no 'Summary' column")
    else:
        try:
            m = {k: v for k, v in json.loads(mapping or "{}").items() if k in FIELDS and v}
        except (json.JSONDecodeError, AttributeError):
            raise Unprocessable("mapping must be a JSON object of field -> column") from None
    missing = [c for k, c in m.items() if k in FIELDS and isinstance(c, str) and c not in header]
    if not m.get("title"):
        raise Unprocessable("Map a column to 'title'")
    if missing:
        raise Unprocessable(f"Columns not found in the file: {', '.join(missing)}")

    async with elevated(ctx.db):
        done = {r for r in (await ctx.db.execute(text(
            "SELECT external_key FROM import_records WHERE project_id = :p AND source = :s"),
            {"p": project_id, "s": source})).scalars()}
    items, errors, skipped, seen = [], [], 0, set()
    for n, row in enumerate(rows, start=2):                # row 1 is the header
        try:
            it = normalise(header, row, m, internal)
        except ValueError as e:
            errors.append({"row": n, "error": str(e)})
            continue
        key = it["external_key"] or f"row-{n}"
        if key in done or key in seen:
            skipped += 1
            continue
        seen.add(key)
        it["external_key"] = key
        items.append(it)
    summary: dict[str, Any] = {"rows": len(rows), "would_create" if dry_run else "created": len(items),
                               "skipped_already_imported": skipped, "errors": errors[:200],
                               "by_type": _count(items, "type"), "by_status": _count(items, "status"),
                               "headers": header}
    if dry_run:
        summary["preview"] = [{k: (str(v) if isinstance(v, Decimal) else v) for k, v in it.items()
                               if k not in ("comments", "attachments")} | {"comments": len(it["comments"])}
                              for it in items[:20]]
        return summary
    created, linked = await _write(ctx, project, org, source, items)
    summary["created_keys"] = created[:200]
    summary["linked_parents"] = linked
    await audit(ctx.db, actor_id=p.user_id, actor_kind="staff", action="import.run", entity_type="project",
                entity_id=project_id, organization_id=org.id,
                after={"source": source, "created": len(created), "skipped": skipped, "errors": len(errors),
                       "file": (file.filename or "")[:200]}, ip=ctx.ip)
    return summary


def _count(items: list[dict[str, Any]], key: str) -> dict[str, int]:
    out: dict[str, int] = {}
    for it in items:
        out[it[key]] = out.get(it[key], 0) + 1
    return out


async def _write(ctx: Ctx, project: Project, org: Organization, source: str,
                 items: list[dict[str, Any]]) -> tuple[list[dict[str, str]], int]:
    p, now = ctx.principal, utcnow()
    by_ext: dict[str, Ticket] = {}
    created: list[dict[str, str]] = []
    label = "Jira" if source == "jira" else "CSV"
    async with elevated(ctx.db):
        for it in items:
            footer = f"\n\n---\nImported from {label} {it['display_key']}."
            if it["attachments"]:
                footer += " Source attachments (sign-in to the source system required):\n" + \
                          "\n".join(f"- {a.split(';')[-1]}" for a in it["attachments"])
            t = Ticket(key=await allocate_key(ctx, org, project), organization_id=org.id, project_id=project.id,
                       reporter_id=p.user_id, type=WorkItemType(it["type"]), status=Status.new, title=it["title"],
                       description=(it["description"] + footer)[:50000], priority=it["priority"],
                       story_points=it["story_points"], labels=it["labels"])
            ctx.db.add(t)
            await ctx.db.flush()
            await ctx.db.refresh(t)
            await record_transition(ctx, t, None, Status.new, f"imported from {label} {it['display_key']}")
            if org.kind == OrgKind.customer:
                await sla.on_create(ctx.db, t, now)
            target = Status(it["status"])
            if target != Status.new:
                t.status = target
                if target in (Status.closed, Status.rejected):
                    t.closed_at = now
                await ctx.db.flush()
                await record_transition(ctx, t, Status.new, target,
                                        f"imported (source status: {it['source_status'] or 'none'})")
                if org.kind == OrgKind.customer:
                    await sla.on_transition(ctx.db, t, Status.new, target, now)
            for c in it["comments"]:
                parts = c.split(";", 2)
                body = f"Imported comment ({parts[0]}):\n\n{parts[2]}" if len(parts) == 3 else f"Imported comment:\n\n{c}"
                await ctx.db.execute(text("""INSERT INTO ticket_comments (ticket_id, organization_id, author_id, content,
                    is_internal) VALUES (:t, :o, :a, :c, true)"""),
                    {"t": t.id, "o": org.id, "a": p.user_id, "c": clean_text(body)[:50000]})
            await ctx.db.execute(text("""INSERT INTO import_records (project_id, source, external_key, ticket_id, imported_by)
                                         VALUES (:p, :s, :k, :t, :u)"""),
                                 {"p": project.id, "s": source, "k": it["external_key"], "t": t.id, "u": p.user_id})
            await audit(ctx.db, actor_id=p.user_id, actor_kind="staff", action="ticket.import", entity_type="ticket",
                        entity_id=t.id, organization_id=org.id,
                        after={"source": source, "source_key": it["display_key"], "status": t.status.value}, ip=ctx.ip)
            by_ext[it["external_key"]] = t
            created.append({"source_key": it["display_key"], "key": t.key})
        linked = 0
        for it in items:                                     # second pass: hierarchy, where types allow it
            child, parent = by_ext.get(it["external_key"]), by_ext.get(it["parent_key"]) if it["parent_key"] else None
            if child and parent and parent.type in ALLOWED_PARENTS.get(child.type, frozenset()):
                child.parent_id = parent.id
                linked += 1
        await ctx.db.flush()
    return created, linked
