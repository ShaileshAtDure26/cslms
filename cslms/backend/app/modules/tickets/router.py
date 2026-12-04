"""/api/v1/tickets — work item intake, tracking, triage, transitions, comments."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from fastapi import APIRouter, Body, Query, status
from fastapi.exceptions import RequestValidationError
from pydantic import BaseModel, ValidationError

from app.core.principal import Ctx
from app.models import Status, WorkItemType
from app.modules.tickets import schemas as sc
from app.modules.tickets import service
from app.modules.workflow.fsm import TransitionInput
from app.modules.workflow.service import transition

router = APIRouter(prefix="/api/v1/tickets", tags=["tickets"])


def parse[M: BaseModel](model: type[M], data: Any) -> M:
    try:
        return model.model_validate(data)
    except ValidationError as e:
        raise RequestValidationError(e.errors()) from None


@router.post("", status_code=status.HTTP_201_CREATED, summary="Submit a request/defect (PORT-02) or create a work item")
async def create_ticket(ctx: Ctx, payload: dict[str, Any] = Body(...)):
    model = sc.TicketCreateCustomer if ctx.principal.is_customer else sc.TicketCreateStaff
    t = await service.create(ctx, parse(model, payload))
    return await service.project_out(ctx, t)


@router.get("", response_model=sc.TicketPage, summary="List tickets in scope (paginated, max 100)")
async def list_tickets(ctx: Ctx,
                       status_: list[Status] | None = Query(default=None, alias="status"),
                       type_: list[WorkItemType] | None = Query(default=None, alias="type"),
                       project_id: str | None = None, q: str | None = Query(default=None, max_length=200),
                       limit: int = Query(default=25, ge=1, le=100), cursor: str | None = None):
    f = parse(sc.SearchRequest, {"status": status_ if ctx.principal.is_staff else None, "type": type_,
                                 "project_id": project_id, "q": q, "limit": limit, "cursor": cursor})
    return await service.search(ctx, f)


@router.post("/search", response_model=sc.TicketPage, summary="Structured search with tenant-safe facets (REP-01)")
async def search_tickets(ctx: Ctx, body: sc.SearchRequest):
    return await service.search(ctx, body, with_facets=True)


@router.get("/{ref}", summary="Get by id or key")
async def get_ticket(ctx: Ctx, ref: str):
    return await service.project_out(ctx, await service.resolve(ctx, ref))


@router.patch("/{ref}", summary="Update fields (optimistic lock via `version`)")
async def update_ticket(ctx: Ctx, ref: str, payload: dict[str, Any] = Body(...)):
    model = sc.TicketUpdateCustomer if ctx.principal.is_customer else sc.TicketUpdateStaff
    t = await service.update(ctx, ref, parse(model, payload))
    return await service.project_out(ctx, t)


@router.post("/{ref}/transitions", summary="Workflow transition (§4 matrix, server-enforced)")
async def transition_ticket(ctx: Ctx, ref: str, body: sc.TransitionRequest):
    t = await service.resolve(ctx, ref, for_update=True)
    fields = body.model_dump(exclude={"to_status", "reason"}, exclude_none=True)
    t = await transition(ctx, t, body.to_status, TransitionInput(reason=body.reason, fields=fields))
    await ctx.db.refresh(t)
    return await service.project_out(ctx, t)


@router.get("/{ref}/transitions", response_model=list[sc.TransitionOut], summary="Lifecycle history (staff)")
async def ticket_history(ctx: Ctx, ref: str):
    return await service.history(ctx, ref)


@router.get("/{ref}/comments", summary="Comments (customers: public only) and internal notes (staff)")
async def list_comments(ctx: Ctx, ref: str, limit: int = Query(default=100, ge=1, le=100),
                        before: datetime | None = None):
    return await service.list_comments(ctx, ref, limit=limit, before=before)


@router.post("/{ref}/comments", status_code=status.HTTP_201_CREATED,
             summary="Post a public comment or (staff) an internal note — audience must be explicit (COM-02)")
async def add_comment(ctx: Ctx, ref: str, payload: dict[str, Any] = Body(...)):
    model = sc.CommentCreateCustomer if ctx.principal.is_customer else sc.CommentCreateStaff
    c = await service.add_comment(ctx, ref, parse(model, payload))
    return {"id": c.id, "audience": "internal" if c.is_internal else "public", "created_at": c.created_at}
