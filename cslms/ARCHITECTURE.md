# CSLMS Architecture

**Audience:** developers who are new to the CSLMS codebase.
**Applies to:** version 1.0.0-rc1, database migration 0021.

This is the overview. For deeper detail, see:
- [docs/09-developer-guide.md](docs/09-developer-guide.md): the full guide, with extension recipes.
- [docs/02-architecture.md](docs/02-architecture.md): security design and architecture decision records (ADRs).
- [docs/03-database-design.md](docs/03-database-design.md): the table catalogue and the row-level security contract.

---

## 1. What CSLMS is

CSLMS (Customer and Software Lifecycle Management System) is a self-hosted platform. It covers the whole path of a customer request, from intake through triage, requirements, change control (CCB), agile delivery, QA and release. Each step is traceable, and customer organisations (tenants) are strictly isolated from each other.

There are two kinds of users:
- **Customers** use the **Customer Portal** (`/portal/`). They submit and track requests, read release notes and use the help centre.
- **Staff** use the **Staff Workspace** (`/workspace/`) for triage, delivery, QA, releases, reporting and administration.

## 2. System overview

CSLMS is a **modular monolith**: one FastAPI application, split into business modules by Python package. A background worker runs alongside it, and two React single-page apps (SPAs) form the frontend. PostgreSQL is the single source of truth.

```
 Customer browser (/portal/)   Staff browser (/workspace/)   CI/CD, Git hosts, mail provider
            │                           │                               │
            └─────────────┬─────────────┘                               │
                          ▼                                             │
              ┌────────────────────────┐                                │
              │ web (nginx :8080)      │◄───────────────────────────────┘
              │ serves both SPAs,      │  /api/*  /scim/*  /healthz/*
              │ proxies to the API     │
              └───────────┬────────────┘
                          ▼
              ┌────────────────────────┐        ┌────────────────────────────┐
              │ api (FastAPI :8000)    │        │ worker (python -m app.worker)│
              │ stateless, N processes │        │ outbox → e-mail, webhooks,  │
              │ DB role: cslms_app     │        │ SLA timers, audit sealing,  │
              └─────┬────────────┬─────┘        │ data retention              │
                    │            │              └──────────────┬─────────────┘
                    ▼            ▼                             ▼
           ┌──────────────┐ ┌──────────┐            (same database, system context)
           │ PostgreSQL 16│ │ Valkey 8 │
           │ RLS, outbox, │ │ rate     │    Attachment storage volume
           │ full-text    │ │ limits   │    (served only through the API)
           └──────────────┘ └──────────┘
```

| Layer | Technology |
|---|---|
| API | Python 3.12+, FastAPI 0.165, Pydantic 2, SQLAlchemy 2.0 (async), asyncpg |
| Database | PostgreSQL 16 with row-level security (RLS); migrations are plain SQL run by Alembic |
| Cache / rate limiting | Valkey 8 (Redis protocol); optional in local development |
| Frontend | React 18, TypeScript 5.6, Vite 8, react-router 7; no UI framework |
| Web tier | nginx: static files, security headers, reverse proxy |
| Packaging | Docker Compose (single host), Helm chart (Kubernetes) |
| Tests | pytest + httpx against a real PostgreSQL; Vitest for the frontend |

## 3. Repository layout

```
<repository root>/
├── cslms/                      the application (everything that runs)
│   ├── README.md               quick start and operations commands
│   ├── ARCHITECTURE.md         this file
│   ├── PROJECT_PROCESS.md      business processes and request flows
│   ├── STARTUP_GUIDE.md        set up and run from scratch
│   ├── RESTRUCTURING_REPORT.md what the Dec 2026 clean-up changed
│   ├── backend/                FastAPI API + worker (section 4)
│   ├── frontend/               React portal + workspace (section 5)
│   ├── deploy/                 Compose, Helm, PostgreSQL init, ops scripts (section 9)
│   └── docs/                   detailed design docs 01–09 + security scan reports
└── docs/
    ├── phase-0-design/         original Phase 0 design pack (ADR-0001…0018, risks, threat model)
    └── specs/                  functional scope document and master development prompt (.docx)
```

Note: the Phase 0 pack proposed Django. That decision was superseded by ADR-0019 (FastAPI), which is recorded in [docs/02-architecture.md](docs/02-architecture.md). Treat `docs/phase-0-design/` as history. The code and `cslms/docs/` describe the system as built.

## 4. Backend (`cslms/backend`)

```
backend/
├── pyproject.toml          dependencies, ruff and pytest configuration
├── Dockerfile              python:3.12-slim image; runs uvicorn as UID 10001
├── alembic.ini             migration runner configuration
├── app/
│   ├── main.py             create_app(): middleware, error handlers, registers every router
│   ├── worker.py           background worker loop
│   ├── cli.py              bootstrap · seed-demo · verify-audit · audit-anchor
│   ├── models.py           SQLAlchemy models and enums (Status, WorkItemType, Severity …)
│   ├── core/               cross-cutting infrastructure (section 4.1)
│   └── modules/            one package per business area (section 4.2)
├── migrations/
│   ├── env.py              Alembic environment; connects as the OWNER role
│   ├── sqlfile.py          run_sql_file() helper
│   ├── rbac_seed.py        seeds roles/permissions from core/rbac.py (migration 0003)
│   ├── sql/NNNN_*.sql      the real DDL, RLS policies and grants
│   └── versions/NNNN_*.py  thin Alembic wrappers that run the matching SQL file
└── tests/                  integration tests per phase, isolation tests, unit tests
```

### 4.1 Core infrastructure (`app/core`)

| File | Responsibility |
|---|---|
| `config.py` | `Settings`: every setting comes from a `CSLMS_*` environment variable. In production it refuses to start with development secrets |
| `db.py` | Async engine; `unit_of_work(ctx)` (one session, one transaction, security context bound); `elevated()` for narrow system lookups |
| `principal.py` | Works out who is calling on every request: JWT or service token → user → role grants re-read from the database. Provides the `Ctx` FastAPI dependency |
| `rbac.py` | The single catalogue of roles and permissions; also seeded into the database |
| `security.py` | Argon2id password hashing, JWT issue/verify, Fernet encryption for secrets at rest |
| `audit.py` | `audit()` writes the audit log and `emit()` writes an outbox event, both inside the caller's transaction. The audit log is a tamper-evident hash chain |
| `errors.py` | `AppError` subclasses → RFC 9457 `problem+json` responses; `CorrelationIdMiddleware` |
| `sanitize.py` | Cleans user-supplied rich text |
| `ratelimit.py` | Per-IP limits (login, webhooks); uses Valkey when configured, otherwise in memory |
| `settings_store.py` | Runtime settings stored in the database and edited from the admin console |

### 4.2 Business modules (`app/modules`)

Each module has a `router.py` (HTTP endpoints) and, where its logic is large, a `service.py`. All routers are mounted under `/api/v1`, except SCIM (`/scim/v2`) and health checks (`/healthz`).

| Module | Responsibility |
|---|---|
| `identity` | Login, refresh-token rotation, logout, TOTP MFA, invitations, password reset; OIDC SSO (`sso.py`), SAML (`saml.py`) |
| `admin` | Organisations, users, role grants, projects (`router.py`); admin console (`console.py`); SCIM 2.0 (`scim.py`); privacy export/erasure and retention (`privacy.py`); service accounts and CI tokens (`service_accounts.py`) |
| `tickets` | Work-item intake, customer and staff views, search, updates with optimistic locking, comments, parent/child hierarchy |
| `workflow` | The lifecycle state machine (`fsm.py`). **The only code allowed to change a ticket's status** |
| `config` | Per-project custom fields (`fields.py`) and workflow rules that can only tighten the base lifecycle (`workflow_rules.py`) |
| `triage` | Support queue and duplicate suggestions |
| `sla` | Business calendars, SLA policies, clocks, pauses, escalations |
| `attachments` | Upload/download through the API; optional ClamAV virus scan |
| `notifications` | Outbox dispatcher, e-mail and webhook delivery, in-app inbox, preferences |
| `requirements` | Technical specs, estimates, risk scoring |
| `ccb` | Change Control Board reviews, votes, quorum, freeze windows |
| `dev` | Sprints and boards |
| `engineering` | Backlog, time logging, CSV import |
| `scm` | Git repositories; signed inbound webhooks (GitHub/GitLab/Gitea) that move tickets automatically |
| `qa` | Test suites, runs and results; JUnit/Cucumber import; defects created automatically from failures |
| `releases` | Releases, manifests, readiness checks, release notes, immutable deployment records |
| `reports` | Dashboards, SLA reports, CSV/XLSX export, saved searches |
| `servicedesk` | Canned replies, CSAT surveys, knowledge base, e-mail-to-ticket, optional AI assistance (Anthropic SDK) |
| `platform` | Health checks (`/healthz/liveness`, `/healthz/readiness`), audit-log reading and verification |

**How modules interact.** Modules call each other's service functions directly, in-process and inside the same transaction. For example, `tickets` calls `sla` when a ticket is created, and `scm`, `qa` and `releases` all call `workflow.service.transition()`. Anything asynchronous (notifications, e-mail, webhooks) is decoupled through the **outbox**: a module calls `emit()`, and the worker processes the event later.

## 5. Frontend (`cslms/frontend`)

One Vite project builds **two separate bundles**, so customers never download staff code.

```
frontend/
├── package.json, package-lock.json   dependencies and scripts (dev, build, typecheck, test)
├── vite.config.ts      three HTML entry points; dev proxy /api and /healthz → 127.0.0.1:8000
├── tsconfig.json       strict TypeScript
├── index.html          landing page: choose portal or workspace
├── portal/index.html   loads src/portal/main.tsx
├── workspace/index.html loads src/workspace/main.tsx
├── nginx.conf          production web server: security headers, SPA fallbacks, API proxy
├── Dockerfile          node:22 build stage → nginx-unprivileged runtime
└── src/
    ├── portal/                 customer SPA
    │   ├── main.tsx            routes, layout, auth gate
    │   └── pages/              Requests, NewRequest, RequestDetail, ReleaseNotes, Organization
    ├── workspace/              staff SPA
    │   ├── main.tsx            routes, navigation (permission-aware), auth gate
    │   ├── pages/              Queue, Search, Backlog, Board, Time, CCB, QA, Knowledge, Releases, Ticket
    │   │   └── admin/          AdminPage + tabs: Users, Customers, MasterData, ProjectConfig,
    │   │                       Integrations, Sso, Scim, Privacy
    │   └── components/         AiPanel, AnalysisPanel, Burndown, ImportDialog, CannedPicker,
    │                           WorkItemWidgets (staff picker, new-item dialog, planning/time panels …)
    └── shared/                 used by both SPAs
        ├── api/                api.ts (fetch client, token refresh, ApiError) · types.ts (DTOs)
        ├── auth/               auth.tsx (AuthProvider, useAuth, can()) ·
        │                       AccountFlows.tsx (accept invite, forgot/reset password, MFA enrolment, branding)
        ├── components/         ui.tsx (UI kit, useAsync, LoginScreen) · Markdown · TrendChart · Csat · CustomFields
        ├── hooks/              useComments.ts
        ├── utils/              format.ts (dates, status labels)
        ├── pages/              AccountPage · DashboardView · KnowledgeBase (help centre)
        └── styles/             styles.css (single stylesheet, light/dark)
```

**Conventions**
- Pages are route-level components (`*Page.tsx`). Components are reusable pieces used inside pages.
- File names use PascalCase when the main export is a component. Plain modules use camelCase (`api.ts`, `auth.tsx`, `ui.tsx`, `format.ts`, `useComments.ts`).
- All HTTP calls go through `api<T>()` in `shared/api/api.ts`. Load data with `useAsync()` from `shared/components/ui.tsx`.
- The UI hides actions a user can't perform, but **the API is always the authority**.

## 6. Frontend–backend communication

- **Same origin.** In production, nginx serves the SPAs and proxies `/api/`, `/scim/` and `/healthz/` to the API on the same host and port, so there is no CORS. In development, the Vite dev server (`:5173`) proxies `/api` and `/healthz` to `127.0.0.1:8000`.
- **API style.** JSON REST under `/api/v1`. Interactive OpenAPI docs are at `/api/docs`, outside production only.
- **Errors.** Every error is RFC 9457 `application/problem+json` with `status`, `title`, `detail`, `correlation_id` and optional `errors[]`. The client throws these as `ApiError`, and pages show them with `<ErrorBanner>`.
- **Tracing.** Each request gets an `X-Correlation-ID`. It appears in logs, error bodies and audit rows.

### API integration flow (one call)

```
Page component
  → useAsync(() => api<T>("/api/v1/..."))           shared/components/ui.tsx
  → api(): adds "Authorization: Bearer <access token held in memory>"   shared/api/api.ts
  → nginx /api/ → FastAPI
       CorrelationIdMiddleware → route → Ctx dependency (auth + one DB transaction) → handler
  ← 2xx JSON  → typed result in the page
  ← 401       → api() refreshes the session once (single-flight) and retries
  ← 4xx/5xx   → ApiError(problem) → <ErrorBanner>
```

## 7. Authentication and authorisation

| Concern | How it works |
|---|---|
| Password login | `POST /api/v1/auth/login`: Argon2id verification, lockout after 5 failures, rate limited per IP, optional TOTP |
| Access token | JWT valid for 15 minutes. **Held in browser memory only**, never in localStorage or sessionStorage |
| Refresh token | HttpOnly, `SameSite=Strict` cookie scoped to `/api/v1/auth`. Rotated on every use; reusing an old token revokes the whole token family |
| Session restore | On page load, the SPA calls `/auth/refresh` and then `/auth/me` |
| SSO | Per-organisation OpenID Connect or SAML. When SSO is enabled, password login is disabled for that organisation |
| Provisioning | SCIM 2.0 at `/scim/v2` |
| Machine access | Service-account tokens `cslms_pat_…` for CI/CD (QA results import, deployment hooks) |
| Authorisation | Role grants are scoped globally, to an organisation or to a project (`core/rbac.py`). **Permissions are re-read from the database on every request**, so a suspension or revoked role takes effect immediately. Workflow transitions are authorised by role inside `fsm.py` |
| Tenant isolation | Three layers: (1) every tenant row carries `organization_id`, with composite foreign keys; (2) the application takes the tenant from the session and returns 404 for anything outside scope; (3) PostgreSQL RLS. The runtime role `cslms_app` cannot bypass RLS |

## 8. Database

- **PostgreSQL 16**, database `cslms`, with two roles created by [deploy/postgres/init/01-roles.sh](deploy/postgres/init/01-roles.sh):
  - `cslms_owner` owns the schema and runs migrations (`CSLMS_DATABASE_OWNER_URL`).
  - `cslms_app` is the runtime role. It has data access (DML) only, uses `NOBYPASSRLS` and is not the owner (`CSLMS_DATABASE_URL`).
- **Extensions:** `pg_trgm` (duplicate detection, search) and `citext` (case-insensitive e-mail addresses).
- **Migrations:** `backend/migrations/sql/0001…0021`, forward-only. Each SQL file adds its tables together with their RLS policies and grants.
- **Security context:** at the start of each transaction, `db.bind_context()` sets `app.principal_kind`, `app.user_id`, `app.tenant_id` and `app.staff_scope`. RLS policies read these settings. If the context is missing, queries match zero rows.
- **Key table groups:** organisations/users/grants, projects, tickets with comments/attachments/transitions/field values, SLA clocks, CCB reviews/votes, sprints, SCM links, test runs/results, releases/deployments, `audit_log` (hash chain), `outbox_events`, notifications, `system_settings`. The full catalogue is in [docs/03-database-design.md](docs/03-database-design.md).
- **Connections:** SQLAlchemy async engine with pool size 10 + 5 overflow per API process and a 5-second statement timeout.

## 9. Deployment and configuration

| File | Purpose |
|---|---|
| `deploy/docker-compose.yml` | Services: `db`, `valkey`, `migrate` (one-shot), `api`, `worker`, `web`. Optional profiles: `dev` (`mailpit`, `objectstore`, `mock-idp`) and `offsite` (rclone backup copier) |
| `deploy/docker-compose.override.yml` | Local only: publishes PostgreSQL on `127.0.0.1:5434` |
| `deploy/.env.example` | Template for `deploy/.env`. The real `.env` holds secrets and is git-ignored |
| `deploy/helm/cslms` | Kubernetes chart (api, worker, web, migrate job, availability) |
| `deploy/scripts/` | `backup.sh`, `restore.sh`, `fetch-offsite.sh`, `loadtest.py`, `mail-relay.py` |

**Important settings** (environment variables with the `CSLMS_` prefix, see `backend/app/core/config.py`): `DATABASE_URL`, `DATABASE_OWNER_URL`, `VALKEY_URL`, `JWT_SECRET` (at least 32 characters), `DATA_ENCRYPTION_KEY` (Fernet key), `ENVIRONMENT` (`development`/`test`/`staging`/`production`), `SMTP_*`, `PORTAL_BASE_URL`, `STORAGE_PATH`, `INBOUND_MAIL_SECRET`. `ANTHROPIC_API_KEY` (no prefix) enables the optional AI assistance.

## 10. Key dependencies

| Backend | Why |
|---|---|
| fastapi, uvicorn, starlette | HTTP API and server |
| sqlalchemy[asyncio], asyncpg, alembic | Database access and migrations |
| pydantic, pydantic-settings | Request/response validation, configuration |
| argon2-cffi, pyjwt, pyotp, cryptography | Passwords, tokens, MFA, encryption at rest |
| signxml, defusedxml | SAML signature verification, safe XML parsing |
| nh3 | HTML sanitising |
| redis | Valkey client (rate limiting) |
| httpx | Outbound HTTP (SSO discovery, webhooks) |
| openpyxl | XLSX export and import |
| anthropic | Optional AI assistance |

| Frontend | Why |
|---|---|
| react, react-dom, react-router-dom | UI and routing |
| vite, @vitejs/plugin-react, typescript | Build and type checking |
| vitest | Unit tests |
