"""Phase 9.4 — knowledge base.

* Articles: draft -> published -> archived; customer-visible ("public") or internal; per product or all.
* Every save creates a revision row (kb_article_revisions) and an audit entry.
* Customers see only published public articles of products their organisation subscribes to; PostgreSQL
  RLS enforces this as well as the queries below.
* Suggestions (deflection) while a customer types a new request: full-text + trigram similarity.
"""

from __future__ import annotations

import uuid
from typing import Literal

from fastapi import APIRouter, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text

from app.core.audit import audit
from app.core.errors import Forbidden, NotFound, Unprocessable
from app.core.principal import Ctx
from app.core.sanitize import clean_text
from app.modules.tickets import service as tickets
from app.modules.tickets.schemas import _labels

router = APIRouter(prefix="/api/v1", tags=["knowledge base"])
COLS = """a.id, a.project_id, p.key AS project_key, a.title, a.audience, a.status, a.tags, a.version, a.views,
          a.helpful_yes, a.helpful_no, a.published_at, a.updated_at"""


class ArticleIn(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    title: str = Field(min_length=3, max_length=200)
    body: str = Field(default="", max_length=100_000)
    audience: Literal["public", "internal"] = "public"
    status: Literal["draft", "published", "archived"] = "draft"
    project_id: uuid.UUID | None = None
    tags: list[str] = Field(default_factory=list, max_length=15)


def _editor(ctx: Ctx) -> None:
    p = ctx.principal
    if not p.is_staff:
        raise NotFound()
    if not (p.has("ticket.triage") or p.has("dev.manage") or p.has("admin.config") or p.has("requirement.manage")):
        raise Forbidden("Editing the knowledge base requires a support, engineering-lead or architect role")


def _visible_sql(ctx: Ctx) -> str:
    # Staff: everything. Customers: RLS already limits rows; repeat the rule for clarity (defence in depth).
    return "TRUE" if ctx.principal.is_staff else "a.status = 'published' AND a.audience = 'public'"


@router.get("/kb/articles", summary="Search the knowledge base")
async def list_articles(ctx: Ctx, q: str = Query(default="", max_length=200), project_id: uuid.UUID | None = None,
                        status: str | None = Query(default=None, pattern="^(draft|published|archived)$"),
                        limit: int = Query(default=50, ge=1, le=100)):
    where = [_visible_sql(ctx)]
    prm: dict = {"lim": limit}
    if q.strip():
        where.append("(a.search_vector @@ websearch_to_tsquery('english', :q) OR a.title ILIKE :like)")
        prm.update(q=q.strip(), like=f"%{q.strip()}%")
    if project_id:
        where.append("(a.project_id IS NULL OR a.project_id = :p)")
        prm["p"] = project_id
    if status and ctx.principal.is_staff:
        where.append("a.status = :st")
        prm["st"] = status
    order = ("ts_rank(a.search_vector, websearch_to_tsquery('english', :q)) DESC, a.updated_at DESC"
             if q.strip() else "a.updated_at DESC")
    sql = f"SELECT {COLS} FROM kb_articles a LEFT JOIN projects p ON p.id = a.project_id WHERE {' AND '.join(where)} " \
          f"ORDER BY {order} LIMIT :lim"  # noqa: S608 — fixed fragments only; all user values are bound parameters
    return [dict(r) for r in (await ctx.db.execute(text(sql), prm)).mappings()]


@router.get("/kb/suggest", summary="Articles that may answer a request being typed (customer deflection)")
async def suggest(ctx: Ctx, q: str = Query(min_length=3, max_length=200), project_id: uuid.UUID | None = None):
    rows = (await ctx.db.execute(text("""
        SELECT a.id, a.title, ts_rank(a.search_vector, websearch_to_tsquery('english', :q)) AS rank,
               similarity(a.title, :q) AS sim
          FROM kb_articles a
         WHERE a.status = 'published' AND (a.audience = 'public' OR :staff)
           AND (CAST(:p AS uuid) IS NULL OR a.project_id IS NULL OR a.project_id = :p)
           AND (a.search_vector @@ websearch_to_tsquery('english', :q) OR similarity(a.title, :q) > 0.2)
         ORDER BY ts_rank(a.search_vector, websearch_to_tsquery('english', :q)) + similarity(a.title, :q) DESC LIMIT 5"""), {"q": q, "p": project_id, "staff": ctx.principal.is_staff})).mappings()  # noqa: S608
    return [{"id": r["id"], "title": r["title"]} for r in rows]


@router.get("/kb/articles/{aid}")
async def get_article(ctx: Ctx, aid: uuid.UUID):
    row = (await ctx.db.execute(text(f"""SELECT {COLS}, a.body FROM kb_articles a LEFT JOIN projects p ON p.id = a.project_id
                                         WHERE a.id = :i AND {_visible_sql(ctx)}"""), {"i": aid})).mappings().first()  # noqa: S608
    if row is None:
        raise NotFound()
    if ctx.principal.is_customer:
        from app.core.db import elevated
        async with elevated(ctx.db):
            await ctx.db.execute(text("UPDATE kb_articles SET views = views + 1 WHERE id = :i"), {"i": aid})
    return dict(row)


@router.get("/kb/articles/{aid}/revisions", summary="Version history (staff)")
async def revisions(ctx: Ctx, aid: uuid.UUID):
    if not ctx.principal.is_staff:
        raise NotFound()
    rows = (await ctx.db.execute(text("""SELECT r.version, r.title, r.status, r.audience, r.edited_at, u.display_name AS edited_by
        FROM kb_article_revisions r LEFT JOIN users u ON u.id = r.edited_by WHERE r.article_id = :i ORDER BY r.version DESC"""),
        {"i": aid})).mappings()
    return [dict(r) for r in rows]


async def _snapshot(ctx: Ctx, aid: uuid.UUID) -> None:
    await ctx.db.execute(text("""INSERT INTO kb_article_revisions (article_id, version, title, body, status, audience, edited_by)
        SELECT id, version, title, body, status, audience, :u FROM kb_articles WHERE id = :i"""),
        {"i": aid, "u": ctx.principal.user_id})


@router.post("/kb/articles", status_code=201)
async def create_article(ctx: Ctx, body: ArticleIn):
    _editor(ctx)
    aid = uuid.uuid4()
    await ctx.db.execute(text("""INSERT INTO kb_articles (id, project_id, title, body, audience, status, tags, created_by,
        updated_by, published_at) VALUES (:i, :p, :t, :b, :a, CAST(:s AS VARCHAR), :tags, :u, :u, CASE WHEN CAST(:s AS VARCHAR) = 'published' THEN now() END)"""),
        {"i": aid, "p": body.project_id, "t": clean_text(body.title), "b": clean_text(body.body), "a": body.audience,
         "s": body.status, "tags": _labels(body.tags), "u": ctx.principal.user_id})
    await _snapshot(ctx, aid)
    await audit(ctx.db, actor_id=ctx.principal.user_id, actor_kind="staff", action="kb.create", entity_type="kb_article",
                entity_id=aid, organization_id=None, after={"title": body.title, "status": body.status,
                                                            "audience": body.audience}, ip=ctx.ip)
    return {"id": aid}


@router.put("/kb/articles/{aid}")
async def update_article(ctx: Ctx, aid: uuid.UUID, body: ArticleIn):
    _editor(ctx)
    before = (await ctx.db.execute(text("SELECT status, audience, version FROM kb_articles WHERE id = :i FOR UPDATE"),
                                   {"i": aid})).mappings().first()
    if before is None:
        raise NotFound()
    await ctx.db.execute(text("""UPDATE kb_articles SET project_id = :p, title = :t, body = :b, audience = :a, status = CAST(:s AS VARCHAR),
        tags = :tags, version = version + 1, updated_by = :u, updated_at = now(),
        published_at = CASE WHEN CAST(:s AS VARCHAR) = 'published' AND published_at IS NULL THEN now() ELSE published_at END WHERE id = :i"""),
        {"i": aid, "p": body.project_id, "t": clean_text(body.title), "b": clean_text(body.body), "a": body.audience,
         "s": body.status, "tags": _labels(body.tags), "u": ctx.principal.user_id})
    await _snapshot(ctx, aid)
    await audit(ctx.db, actor_id=ctx.principal.user_id, actor_kind="staff", action="kb.update", entity_type="kb_article",
                entity_id=aid, organization_id=None, before=dict(before),
                after={"status": body.status, "audience": body.audience, "version": before["version"] + 1}, ip=ctx.ip)
    return {"id": aid, "version": before["version"] + 1}


class FeedbackIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    helpful: bool


@router.post("/kb/articles/{aid}/feedback", summary="Was this article helpful?")
async def feedback(ctx: Ctx, aid: uuid.UUID, body: FeedbackIn):
    if not (await ctx.db.execute(text(f"SELECT 1 FROM kb_articles a WHERE a.id = :i AND {_visible_sql(ctx)}"),  # noqa: S608
                                 {"i": aid})).first():
        raise NotFound()
    from app.core.db import elevated
    col = "helpful_yes" if body.helpful else "helpful_no"
    async with elevated(ctx.db):
        await ctx.db.execute(text(f"UPDATE kb_articles SET {col} = {col} + 1 WHERE id = :i"), {"i": aid})  # noqa: S608
    return {"ok": True}


# ------------------------------------------------------------------ links

@router.get("/tickets/{ref}/kb-links", summary="Knowledge articles linked to an item")
async def item_links(ctx: Ctx, ref: str):
    t = await tickets.resolve(ctx, ref)
    rows = (await ctx.db.execute(text(f"""SELECT a.id, a.title, a.audience, a.status FROM kb_article_links l
        JOIN kb_articles a ON a.id = l.article_id WHERE l.ticket_id = :t AND {_visible_sql(ctx)}
        ORDER BY l.created_at"""), {"t": t.id})).mappings()  # noqa: S608
    return [dict(r) for r in rows]


class LinkIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    article_id: uuid.UUID


@router.post("/tickets/{ref}/kb-links", status_code=201)
async def link_article(ctx: Ctx, ref: str, body: LinkIn):
    if not ctx.principal.is_staff:
        raise NotFound()
    t = await tickets.resolve(ctx, ref)
    a = (await ctx.db.execute(text("SELECT status FROM kb_articles WHERE id = :i"), {"i": body.article_id})).first()
    if a is None:
        raise NotFound()
    if a[0] == "archived":
        raise Unprocessable("Archived articles cannot be linked")
    await ctx.db.execute(text("""INSERT INTO kb_article_links (ticket_id, organization_id, article_id, linked_by)
        VALUES (:t, :o, :a, :u) ON CONFLICT DO NOTHING"""),
        {"t": t.id, "o": t.organization_id, "a": body.article_id, "u": ctx.principal.user_id})
    await audit(ctx.db, actor_id=ctx.principal.user_id, actor_kind="staff", action="kb.link", entity_type="ticket",
                entity_id=t.id, organization_id=t.organization_id, after={"article": str(body.article_id)}, ip=ctx.ip)
    return {"ok": True}


@router.delete("/tickets/{ref}/kb-links/{aid}", status_code=204, response_model=None)
async def unlink_article(ctx: Ctx, ref: str, aid: uuid.UUID) -> None:
    if not ctx.principal.is_staff:
        raise NotFound()
    t = await tickets.resolve(ctx, ref)
    await ctx.db.execute(text("DELETE FROM kb_article_links WHERE ticket_id = :t AND article_id = :a"),
                         {"t": t.id, "a": aid})
