"""CSLMS API application factory."""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.core.config import get_settings
from app.core.db import dispose_engine, get_engine
from app.core.errors import CorrelationIdMiddleware, install_error_handlers
from app.modules.admin import scim as scim_module
from app.modules.admin.console import router as console_router
from app.modules.admin.privacy import router as privacy_router
from app.modules.admin.router import orgs, projects, roles_router, users
from app.modules.admin.scim import admin_router as scim_admin_router
from app.modules.admin.scim import router as scim_router
from app.modules.admin.service_accounts import router as service_accounts_router
from app.modules.attachments.router import router as attachments_router
from app.modules.ccb.router import router as ccb_router
from app.modules.config.fields import router as fields_router
from app.modules.config.workflow_rules import router as workflow_rules_router
from app.modules.dev.router import router as dev_router
from app.modules.engineering.importer import router as import_router
from app.modules.engineering.router import router as engineering_router
from app.modules.identity.router import router as auth_router
from app.modules.identity.saml import router as saml_router
from app.modules.identity.sso import admin_router as sso_admin_router
from app.modules.identity.sso import router as sso_router
from app.modules.notifications.router import router as notifications_router
from app.modules.platform.router import audit_router, health
from app.modules.qa.router import router as qa_router
from app.modules.releases.router import router as releases_router
from app.modules.reports.router import router as reports_router
from app.modules.requirements.router import router as requirements_router
from app.modules.scm.router import router as scm_router
from app.modules.servicedesk.ai import router as ai_router
from app.modules.servicedesk.canned import router as canned_router
from app.modules.servicedesk.csat import router as csat_router
from app.modules.servicedesk.inbound import router as inbound_router
from app.modules.servicedesk.kb import router as kb_router
from app.modules.sla.router import router as sla_router
from app.modules.sla.router import ticket_sla
from app.modules.tickets.router import router as tickets_router
from app.modules.triage.router import router as triage_router

API_VERSION = "1.0.0-rc1"


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    get_settings().assert_safe_for_production()
    get_engine()
    yield
    await dispose_engine()


def create_app() -> FastAPI:
    s = get_settings()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    app = FastAPI(
        title="CSLMS API", version=API_VERSION, lifespan=lifespan,
        description="Customer and Software Lifecycle Management System",
        # Interactive docs are disabled in production (reduce attack surface).
        docs_url=None if s.is_production else "/api/docs",
        redoc_url=None,
        openapi_url=None if s.is_production else "/api/v1/openapi.json",
    )
    if s.cors_origins:
        app.add_middleware(CORSMiddleware, allow_origins=s.cors_origins, allow_credentials=False,
                           allow_methods=["GET", "POST", "PATCH", "DELETE"],
                           allow_headers=["Authorization", "Content-Type", "X-Correlation-ID"])
    app.add_middleware(CorrelationIdMiddleware)
    install_error_handlers(app)
    scim_module.install(app)
    for r in (health, auth_router, sso_router, sso_admin_router, saml_router, scim_router, scim_admin_router, privacy_router, console_router, roles_router, orgs, users, projects, triage_router, reports_router, tickets_router, ticket_sla,
              attachments_router, sla_router, notifications_router, requirements_router, ccb_router,
              dev_router, engineering_router, import_router, canned_router, csat_router, kb_router, inbound_router, ai_router, fields_router, workflow_rules_router, scm_router, qa_router, releases_router, service_accounts_router, audit_router):
        app.include_router(r)
    return app


app = create_app()
