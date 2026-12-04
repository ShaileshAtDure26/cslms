"""SCM repositories, manual links and signed inbound webhooks (DEV-03..05).

Inbound flow: verify signature → idempotency (source, delivery_id) → extract
ticket keys → resolve ONLY within the repository's project → upsert
``scm_links`` → automatic transitions through ``workflow.transition`` as the
``scm-bot`` service principal:
  * branch created                         assigned    -> in_progress   (DEV-04)
  * PR merged to default/main/develop
    AND CI green                           in_progress -> resolved      (DEV-05)
    (fix version must already be set; otherwise an internal note asks for it)
"""

from __future__ import annotations

import hashlib
import json
import secrets
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Request, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import audit
from app.core.db import SYSTEM_CONTEXT, unit_of_work
from app.core.errors import AppError, Conflict, NotFound, PreconditionFailed, Unauthorized
from app.core.principal import Ctx, Principal, RequestContext
from app.core.ratelimit import limiter
from app.core.security import decrypt_secret, encrypt_secret
from app.models import Organization, OrgKind, PrincipalKind, Status, Ticket, TicketComment, User, UserStatus
from app.modules.scm import providers as pv
from app.modules.tickets import service as tickets
from app.modules.workflow.fsm import TransitionInput
from app.modules.workflow.service import transition

router = APIRouter(prefix="/api/v1", tags=["scm"])
MAX_BODY = 1024 * 1024
BOT_EMAIL = "scm-bot@cslms.invalid"
INTEGRATION_BRANCHES = {"main", "master", "develop"}


class PayloadTooLarge(AppError):
    status, title = 413, "Payload Too Large"


class _In(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class RepoIn(_In):
    provider: Literal["github", "gitlab", "gitea"]
    full_name: str = Field(min_length=3, max_length=255, pattern=r"^[A-Za-z0-9_.\-/]+$")
    default_branch: str = Field(default="main", max_length=100)


class ManualLinkIn(_In):
    kind: Literal["commit", "branch", "pull_request"]
    external_id: str = Field(min_length=1, max_length=255)
    url: str = Field(default="", max_length=1024, pattern=r"^(https://.*)?$")
    title: str = Field(default="", max_length=500)
    state: Literal["open", "merged", "closed"] | None = None


# ----------------------------------------------------------- management ----

@router.post("/projects/{project_id}/repositories", status_code=status.HTTP_201_CREATED)
async def add_repository(ctx: Ctx, project_id: UUID, body: RepoIn):
    ctx.principal.require("dev.manage", project_id=project_id)
    if not (await ctx.db.execute(text("SELECT 1 FROM projects WHERE id = :p"), {"p": project_id})).first():
        raise NotFound()
    secret = secrets.token_urlsafe(32)
    try:
        rid = (await ctx.db.execute(text("""
            INSERT INTO scm_repositories (project_id, provider, full_name, default_branch, webhook_secret)
            VALUES (:p, CAST(:pr AS scm_provider), :n, :b, :s) RETURNING id"""),
            {"p": project_id, "pr": body.provider, "n": body.full_name, "b": body.default_branch,
             "s": encrypt_secret(secret)})).scalar_one()
    except IntegrityError:
        raise Conflict("This repository is already registered") from None
    await audit(ctx.db, actor_id=ctx.principal.user_id, actor_kind="staff", action="scm.repository_add",
                entity_type="scm_repository", entity_id=rid, organization_id=None,
                after=body.model_dump(), ip=ctx.ip)
    return {"id": rid, **body.model_dump(), "webhook_url": f"/api/v1/integrations/scm/{rid}",
            "webhook_secret": secret,
            "setup": {"github": "Content type application/json; secret above; events: push, pull_request, "
                                "create, check_suite",
                      "gitlab": "Secret token above; events: push, merge request, pipeline",
                      "gitea": "Content type application/json; secret above; events: push, create, pull_request"}
                     [body.provider]}


@router.get("/projects/{project_id}/repositories")
async def list_repositories(ctx: Ctx, project_id: UUID):
    ctx.principal.require("ticket.read_internal", project_id=project_id)
    rows = (await ctx.db.execute(text("""SELECT id, provider::text AS provider, full_name, default_branch, is_active
                                          FROM scm_repositories WHERE project_id = :p ORDER BY full_name"""),
                                 {"p": project_id})).mappings()
    return [dict(r) for r in rows]


@router.get("/tickets/{ref}/scm-links")
async def ticket_scm_links(ctx: Ctx, ref: str):
    t = await tickets.resolve(ctx, ref)
    ctx.principal.require("ticket.read_internal", org_id=t.organization_id, project_id=t.project_id, hide=True)
    rows = (await ctx.db.execute(text("""
        SELECT l.id, l.kind::text AS kind, l.external_id, l.url, l.title, l.state, l.target_branch, l.source_branch,
               l.ci_status, l.merged_at, l.created_at, r.full_name AS repository
          FROM scm_links l LEFT JOIN scm_repositories r ON r.id = l.repository_id
         WHERE l.ticket_id = :t ORDER BY l.created_at"""), {"t": t.id})).mappings()
    return [dict(r) for r in rows]


@router.post("/tickets/{ref}/scm-links", status_code=status.HTTP_201_CREATED,
             summary="Manually link a commit/branch/PR (e.g. hosts without webhooks)")
async def manual_link(ctx: Ctx, ref: str, body: ManualLinkIn):
    t = await tickets.resolve(ctx, ref)
    ctx.principal.require("dev.link_scm", org_id=t.organization_id, project_id=t.project_id, hide=True)
    lid = (await ctx.db.execute(text("""
        INSERT INTO scm_links (ticket_id, kind, external_id, url, title, state)
        VALUES (:t, CAST(:k AS scm_link_kind), :e, :u, :ti, :st) RETURNING id"""),
        {"t": t.id, "k": body.kind, "e": body.external_id, "u": body.url, "ti": body.title,
         "st": body.state})).scalar_one()
    await audit(ctx.db, actor_id=ctx.principal.user_id, actor_kind="staff", action="scm.manual_link",
                entity_type="ticket", entity_id=t.id, organization_id=t.organization_id,
                after=body.model_dump(), ip=ctx.ip)
    return {"id": lid, **body.model_dump()}


# -------------------------------------------------------------- inbound ----

async def _bot(db: AsyncSession) -> RequestContext:
    internal = (await db.execute(select(Organization).where(Organization.kind == OrgKind.internal))).scalar_one()
    bot = (await db.execute(select(User).where(User.email == BOT_EMAIL))).scalar_one_or_none()
    if bot is None:
        bot = User(organization_id=internal.id, email=BOT_EMAIL, display_name="SCM Integration",
                   kind=PrincipalKind.service, status=UserStatus.active, password_hash=None)
        db.add(bot)
        await db.flush()
    p = Principal(user_id=bot.id, organization_id=internal.id, kind="service", email=bot.email,
                  display_name=bot.display_name, internal_org_id=internal.id)
    return RequestContext(principal=p, db=db, ip=None)


async def _tickets_for(db: AsyncSession, project_id: UUID, keys: set[str]) -> list[Ticket]:
    if not keys:
        return []
    stmt = select(Ticket).where(Ticket.key.in_(keys), Ticket.project_id == project_id).with_for_update()
    return list((await db.execute(stmt)).scalars())


async def _upsert(db: AsyncSession, ticket: Ticket, repo_id: UUID, kind: str, external_id: str, **f) -> None:
    await db.execute(text("""
        INSERT INTO scm_links (ticket_id, repository_id, kind, external_id, url, title, state, target_branch,
                               source_branch, head_sha, merged_at)
        VALUES (:t, :r, CAST(:k AS scm_link_kind), :e, :url, :title, CAST(:state AS varchar(30)), :tb, :sb, :sha,
                CASE WHEN CAST(:state AS varchar(30)) = 'merged' THEN now() END)
        ON CONFLICT (ticket_id, kind, repository_id, external_id) DO UPDATE SET
            url = COALESCE(NULLIF(EXCLUDED.url, ''), scm_links.url),
            title = COALESCE(NULLIF(EXCLUDED.title, ''), scm_links.title),
            state = COALESCE(EXCLUDED.state, scm_links.state),
            target_branch = COALESCE(EXCLUDED.target_branch, scm_links.target_branch),
            source_branch = COALESCE(EXCLUDED.source_branch, scm_links.source_branch),
            head_sha = COALESCE(EXCLUDED.head_sha, scm_links.head_sha),
            merged_at = COALESCE(scm_links.merged_at, EXCLUDED.merged_at),
            updated_at = clock_timestamp()"""),
        {"t": ticket.id, "r": repo_id, "k": kind, "e": external_id[:255], "url": f.get("url", "")[:1024],
         "title": f.get("title", "")[:500], "state": f.get("state"), "tb": f.get("target_branch"),
         "sb": f.get("source_branch"), "sha": f.get("head_sha")})


async def _maybe_resolve(bot: RequestContext, ticket: Ticket, default_branch: str) -> str | None:
    if ticket.status != Status.in_progress:
        return None
    ok = (await bot.db.execute(text("""
        SELECT 1 FROM scm_links WHERE ticket_id = :t AND kind = 'pull_request' AND state = 'merged'
           AND ci_status = 'success' AND target_branch = ANY(:branches) LIMIT 1"""),
        {"t": ticket.id, "branches": sorted(INTEGRATION_BRANCHES | {default_branch})})).first()
    if not ok:
        return None
    if not ticket.fix_version:
        note = "Linked PR is merged with green CI. Set the fix version so the item can be resolved (DEV-05)."
        exists = (await bot.db.execute(select(TicketComment.id).where(
            TicketComment.ticket_id == ticket.id, TicketComment.content == note))).first()
        if not exists:
            bot.db.add(TicketComment(ticket_id=ticket.id, organization_id=ticket.organization_id,
                                     author_id=bot.principal.user_id, content=note, is_internal=True))
        return "awaiting_fix_version"
    try:
        await transition(bot, ticket, Status.resolved,
                         TransitionInput(reason="Auto-resolved: PR merged with passing CI (DEV-05)",
                                         fields={"resolution_code": ticket.resolution_code or "fixed"}),
                         system_actor=True)
        return "resolved"
    except PreconditionFailed as e:
        return f"not resolved: {e.detail}"


@router.post("/integrations/scm/{repo_id}", summary="Inbound signed webhook (GitHub/GitLab/Gitea)",
             dependencies=[Depends(limiter("scm", "webhook_rate_per_minute"))])
async def inbound(repo_id: UUID, request: Request):
    body = await request.body()
    if len(body) > MAX_BODY:
        raise PayloadTooLarge("Webhook payload too large")
    headers = {k.lower(): v for k, v in request.headers.items()}
    async with unit_of_work(SYSTEM_CONTEXT) as db:
        repo = (await db.execute(text("""SELECT id, project_id, provider::text AS provider, default_branch,
                                                webhook_secret, is_active FROM scm_repositories WHERE id = :r"""),
                                 {"r": repo_id})).mappings().first()
        # Unknown repo and bad signature look the same to the caller.
        secret = decrypt_secret(repo["webhook_secret"]) if repo and repo["is_active"] else None
        try:
            if secret is None:
                raise pv.SignatureError("unknown repository")
            pv.verify(repo["provider"], secret, headers, body)
        except pv.SignatureError:
            raise Unauthorized("Webhook signature verification failed") from None
        try:
            payload = json.loads(body)
        except ValueError:
            raise Unauthorized("Webhook signature verification failed") from None
        ev = pv.normalise(repo["provider"], headers, payload)
        if not ev.delivery_id:
            ev.delivery_id = hashlib.sha256(body).hexdigest()
        first = (await db.execute(text("""
            INSERT INTO inbound_webhook_deliveries (source, delivery_id, event, signature_valid, payload)
            VALUES (:s, :d, :e, true, CAST(:p AS jsonb)) ON CONFLICT DO NOTHING RETURNING id"""),
            {"s": repo["provider"], "d": ev.delivery_id[:255], "e": ev.event[:100], "p": body.decode()})).first()
        if not first:
            return {"status": "duplicate", "delivery_id": ev.delivery_id}

        bot = await _bot(db)
        project, default_branch = repo["project_id"], repo["default_branch"]
        result: dict[str, list] = {"linked": [], "transitions": []}

        for sha, message, url in ev.commits:
            for t in await _tickets_for(db, project, pv.keys_in(message)):
                await _upsert(db, t, repo["id"], "commit", sha, url=url, title=message.splitlines()[0] if message else "")
                result["linked"].append(f"{t.key}:commit:{sha[:8]}")
        if ev.branch_created:
            for t in await _tickets_for(db, project, pv.keys_in(ev.branch_created)):
                await _upsert(db, t, repo["id"], "branch", ev.branch_created, source_branch=ev.branch_created)
                result["linked"].append(f"{t.key}:branch")
                if t.status == Status.assigned:
                    await transition(bot, t, Status.in_progress,
                                     TransitionInput(reason=f"Branch '{ev.branch_created}' created (DEV-04)"),
                                     system_actor=True)
                    result["transitions"].append(f"{t.key}:in_progress")
        if ev.pull_request:
            pr = ev.pull_request
            for t in await _tickets_for(db, project, pv.keys_in(pr.title, pr.source_branch)):
                await _upsert(db, t, repo["id"], "pull_request", pr.number, url=pr.url, title=pr.title,
                              state=pr.state, target_branch=pr.target_branch, source_branch=pr.source_branch,
                              head_sha=pr.head_sha)
                result["linked"].append(f"{t.key}:pr#{pr.number}:{pr.state}")
                if pr.state == "merged" and (r := await _maybe_resolve(bot, t, default_branch)):
                    result["transitions"].append(f"{t.key}:{r}")
        if ev.ci:
            sha, branch, ci_status = ev.ci
            rows = (await db.execute(text("""
                UPDATE scm_links SET ci_status = :st, updated_at = clock_timestamp()
                 WHERE repository_id = :r AND kind = 'pull_request'
                   AND ((CAST(:sha AS text) IS NOT NULL AND head_sha = :sha)
                        OR (CAST(:br AS text) IS NOT NULL AND source_branch = :br))
                RETURNING ticket_id"""), {"st": ci_status, "r": repo["id"], "sha": sha, "br": branch})).scalars().all()
            for tid in dict.fromkeys(rows):
                t = (await db.execute(select(Ticket).where(Ticket.id == tid).with_for_update())).scalar_one()
                result["linked"].append(f"{t.key}:ci:{ci_status}")
                if ci_status == "success" and (r := await _maybe_resolve(bot, t, default_branch)):
                    result["transitions"].append(f"{t.key}:{r}")

        await db.execute(text("UPDATE inbound_webhook_deliveries SET processed_at = now() WHERE id = :id"),
                         {"id": first[0]})
        return {"status": "processed", "event": ev.event, **result}
