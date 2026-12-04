"""Attachments: upload, list, download — always through authorised endpoints (COM-03, SEC-T07)."""

from __future__ import annotations

import asyncio
import uuid
from typing import Literal

from fastapi import APIRouter, Form, UploadFile, status
from fastapi.responses import FileResponse
from sqlalchemy import text

from app.core.audit import audit, emit
from app.core.config import get_settings
from app.core.errors import NotFound, Unprocessable
from app.core.principal import Ctx
from app.modules.attachments.storage import clamav_scan, get_storage, safe_filename, sha256, sniff
from app.modules.tickets import service as tickets

router = APIRouter(prefix="/api/v1", tags=["attachments"])
_DOWNLOADABLE = ("clean", "skipped")


async def _read_limited(upload: UploadFile, limit: int) -> bytes:
    buf = bytearray()
    while chunk := await upload.read(64 * 1024):
        buf += chunk
        if len(buf) > limit:
            raise Unprocessable(f"File exceeds the {limit // (1024 * 1024)} MB limit")
    return bytes(buf)


@router.post("/tickets/{ref}/attachments", status_code=status.HTTP_201_CREATED)
async def upload(ctx: Ctx, ref: str, file: UploadFile,
                 audience: Literal["public", "internal"] | None = Form(default=None)):
    t = await tickets.resolve(ctx, ref)
    p = ctx.principal
    p.require("attachment.upload", org_id=t.organization_id, project_id=t.project_id)
    if p.is_customer:
        if audience == "internal":
            raise Unprocessable("Customers can only upload customer-visible attachments")
        is_internal = False
    else:
        if audience is None:
            raise Unprocessable("audience is required for staff uploads (public or internal)")
        is_internal = audience == "internal"
        if is_internal:
            p.require("comment.internal", org_id=t.organization_id, project_id=t.project_id)

    data = await _read_limited(file, get_settings().max_upload_bytes)
    return await store_attachment(ctx, t, file.filename or "file", data, is_internal)


async def store_attachment(ctx, t, filename: str, data: bytes, is_internal: bool) -> dict:
    """Validate (size, type sniffing, optional malware scan), store, audit and announce one attachment."""
    p = ctx.principal
    s = get_settings()
    if not data:
        raise Unprocessable("Empty file")
    if len(data) > s.max_upload_bytes:
        raise Unprocessable("File is too large")
    name = safe_filename(filename)
    mime = sniff(data, name)
    if mime is None:
        raise Unprocessable("File type is not allowed or does not match its extension")
    scan = "skipped"
    if s.attachment_scan == "clamav":
        scan = await asyncio.to_thread(clamav_scan, data)
        if scan == "infected":
            await audit(ctx.db, actor_id=p.user_id, actor_kind=p.kind, action="attachment.rejected_malware",
                        entity_type="ticket", entity_id=t.id, organization_id=t.organization_id,
                        after={"file_name": name}, ip=ctx.ip)
            raise Unprocessable("The file was rejected by the malware scanner")

    storage = get_storage()
    key = storage.new_key()
    await asyncio.to_thread(storage.write, key, data)
    att_id = uuid.uuid4()
    await ctx.db.execute(text("""
        INSERT INTO ticket_attachments (id, ticket_id, organization_id, uploader_id, file_name, content_type,
                                        size_bytes, sha256, storage_key, is_internal, scan_status)
        VALUES (:id, :t, :o, :u, :n, :ct, :sz, :h, :k, :int, CAST(:scan AS scan_status))"""),
        {"id": att_id, "t": t.id, "o": t.organization_id, "u": p.user_id, "n": name, "ct": mime,
         "sz": len(data), "h": sha256(data), "k": key, "int": is_internal, "scan": scan})
    await audit(ctx.db, actor_id=p.user_id, actor_kind=p.kind, action="attachment.upload", entity_type="attachment",
                entity_id=att_id, organization_id=t.organization_id,
                after={"ticket_id": str(t.id), "file_name": name, "is_internal": is_internal, "size": len(data)},
                ip=ctx.ip)
    await emit(ctx.db, event_type="attachment.created", aggregate_type="ticket", aggregate_id=t.id,
               organization_id=t.organization_id, payload={"attachment_id": str(att_id), "is_internal": is_internal})
    return {"id": att_id, "file_name": name, "content_type": mime, "size_bytes": len(data),
            "audience": "internal" if is_internal else "public"}


@router.get("/tickets/{ref}/attachments")
async def list_attachments(ctx: Ctx, ref: str):
    t = await tickets.resolve(ctx, ref)
    sql = """SELECT id, file_name, content_type, size_bytes, is_internal, scan_status::text AS scan, created_at
               FROM ticket_attachments WHERE ticket_id = :t"""
    if ctx.principal.is_customer or not ctx.principal.has("ticket.read_internal", org_id=t.organization_id):
        sql += " AND NOT is_internal"            # explicit, on top of RLS
    rows = (await ctx.db.execute(text(sql + " ORDER BY created_at"), {"t": t.id})).mappings()
    cust = ctx.principal.is_customer
    return [{"id": r["id"], "file_name": r["file_name"], "content_type": r["content_type"],
             "size_bytes": r["size_bytes"], "created_at": r["created_at"],
             "available": r["scan"] in _DOWNLOADABLE,
             **({} if cust else {"audience": "internal" if r["is_internal"] else "public"})} for r in rows]


@router.get("/attachments/{attachment_id}/download")
async def download(ctx: Ctx, attachment_id: uuid.UUID):
    row = (await ctx.db.execute(text("""
        SELECT ticket_id, file_name, content_type, storage_key, is_internal, scan_status::text AS scan
          FROM ticket_attachments WHERE id = :id"""), {"id": attachment_id})).mappings().first()   # RLS-scoped
    if row is None or row["scan"] not in _DOWNLOADABLE:
        raise NotFound()
    t = await tickets.resolve(ctx, str(row["ticket_id"]))   # applies own-ticket / project scoping too
    if row["is_internal"] and (ctx.principal.is_customer or not ctx.principal.has(
            "ticket.read_internal", org_id=t.organization_id, project_id=t.project_id)):
        raise NotFound()
    path = get_storage().path(row["storage_key"])
    if not path.exists():
        raise NotFound()
    await audit(ctx.db, actor_id=ctx.principal.user_id, actor_kind=ctx.principal.kind, action="attachment.download",
                entity_type="attachment", entity_id=attachment_id, organization_id=t.organization_id, ip=ctx.ip)
    # Always a download, never rendered inline; the browser must not sniff a different type.
    return FileResponse(path, media_type=row["content_type"], filename=row["file_name"],
                        content_disposition_type="attachment",
                        headers={"Content-Security-Policy": "default-src 'none'; sandbox"})
