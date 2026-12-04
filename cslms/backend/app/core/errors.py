"""RFC 9457 problem+json errors and correlation IDs (SEC-10).

* Every response carries ``X-Correlation-ID``.
* Unhandled exceptions are logged with stack trace server-side; the client
  receives a generic 500 with only the correlation ID.
* Not-found and forbidden object reads are indistinguishable (AUTH-03).
"""

from __future__ import annotations

import contextvars
import logging
import re
import secrets
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.types import ASGIApp, Message, Receive, Scope, Send

log = logging.getLogger("cslms")
correlation_id_var: contextvars.ContextVar[str] = contextvars.ContextVar("correlation_id", default="-")
_CID_RE = re.compile(r"^[A-Za-z0-9\-]{8,64}$")
PROBLEM = "application/problem+json"


class AppError(Exception):
    status = 400
    title = "Bad Request"
    type_ = "about:blank"

    def __init__(self, detail: str = "", *, errors: list[dict[str, Any]] | None = None):
        super().__init__(detail)
        self.detail = detail or self.title
        self.errors = errors or []


class Unauthorized(AppError):
    status, title = 401, "Unauthorized"


class NotFound(AppError):
    status, title = 404, "Not Found"

    def __init__(self, detail: str = "Resource not found", **kw: Any):  # constant body (anti-enumeration)
        super().__init__("Resource not found", **kw)


class Forbidden(AppError):
    status, title = 403, "Forbidden"


class MfaEnrolmentRequired(AppError):
    status, title, type_ = 403, "MFA Enrolment Required", "urn:cslms:problem:mfa-enrolment-required"


class Conflict(AppError):
    status, title = 409, "Conflict"


class InvalidTransition(AppError):
    status, title, type_ = 400, "Invalid State Transition", "urn:cslms:problem:invalid-transition"


class PreconditionFailed(AppError):
    status, title, type_ = 422, "Workflow Precondition Failed", "urn:cslms:problem:precondition"


class Unprocessable(AppError):
    status, title = 422, "Unprocessable Entity"


def _problem(status: int, title: str, detail: str, type_: str = "about:blank",
             errors: list[dict[str, Any]] | None = None, headers: dict[str, str] | None = None) -> JSONResponse:
    body: dict[str, Any] = {"type": type_, "title": title, "status": status, "detail": detail,
                            "correlation_id": correlation_id_var.get()}
    if errors:
        body["errors"] = errors
    return JSONResponse(body, status_code=status, media_type=PROBLEM, headers=headers)


class CorrelationIdMiddleware:
    """Pure ASGI middleware (no BaseHTTPMiddleware: keeps contextvars intact)."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        incoming = dict(scope.get("headers") or []).get(b"x-correlation-id", b"").decode("latin-1")
        cid = incoming if _CID_RE.match(incoming) else secrets.token_hex(12)
        token = correlation_id_var.set(cid)

        async def send_wrapper(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = list(message.get("headers", []))
                headers.append((b"x-correlation-id", cid.encode()))
                headers.append((b"x-content-type-options", b"nosniff"))
                headers.append((b"cache-control", b"no-store"))
                message["headers"] = headers
            await send(message)

        try:
            await self.app(scope, receive, send_wrapper)
        finally:
            correlation_id_var.reset(token)


def install_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(AppError)
    async def _app_error(_: Request, exc: AppError) -> JSONResponse:
        headers = {"WWW-Authenticate": "Bearer"} if exc.status == 401 else getattr(exc, "headers", None)
        return _problem(exc.status, exc.title, exc.detail, exc.type_, exc.errors, headers)

    @app.exception_handler(RequestValidationError)
    async def _validation(_: Request, exc: RequestValidationError) -> JSONResponse:
        # Echo locations/messages only, never the submitted input values.
        errs = [{"loc": list(e.get("loc", [])), "msg": e.get("msg", ""), "type": e.get("type", "")}
                for e in exc.errors()]
        return _problem(422, "Validation Failed", "Request body or parameters are invalid", errors=errs)

    @app.exception_handler(StarletteHTTPException)
    async def _http(_: Request, exc: StarletteHTTPException) -> JSONResponse:
        detail = exc.detail if isinstance(exc.detail, str) else "Error"
        if exc.status_code == 404:
            detail = "Resource not found"
        return _problem(exc.status_code, detail, detail, headers=getattr(exc, "headers", None))

    @app.exception_handler(Exception)
    async def _unhandled(_: Request, exc: Exception) -> JSONResponse:
        log.exception("unhandled error", extra={"correlation_id": correlation_id_var.get()})
        return _problem(500, "Internal Server Error",
                        "An unexpected error occurred. Quote the correlation_id when contacting support.")
