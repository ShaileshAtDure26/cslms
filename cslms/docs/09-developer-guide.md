# CSLMS — Developer Guide: Architecture, Flows and How to Extend

**Audience:** developers taking over CSLMS (Customer and Software Lifecycle Management System) for further enhancement.
**System version:** 1.0.0-rc1, Phases 1–9 delivered, database migration 0021.
**Read with:** `02-architecture.md` (security design and ADRs), `03-database-design.md` (schema and RLS contract), `04-phase-plan.md` (what each phase delivered), `05-traceability.md` (requirement → code → test).

This guide covers how the pieces fit together, how a request moves through the system, and the rules you must follow when you add to it. Each "how to extend" recipe in section 9 is a checklist you can follow step by step.

---

## 1. System at a glance

CSLMS is one **modular monolith**. A single FastAPI application is split into modules by package. Next to it run a background worker and two React single-page apps. PostgreSQL is the only source of truth.

```
  Browser: Customer Portal (/portal/)     Browser: Staff Workspace (/workspace/)     CI/CD, Git hosts, mail provider
              │                                        │                                       │
              └──────────────────────┬─────────────────┘                                       │
                                     ▼                                                         │
                     ┌──────────────────────────────┐                                          │
                     │  web  (nginx)                 │◄─────────────────────────────────────────┘
                     │  serves both SPAs,            │   /api/*  /scim/*  /healthz/*
                     │  proxies /api to the API      │
                     └──────────────┬───────────────┘
                                    ▼
                     ┌──────────────────────────────┐        ┌──────────────────────────────┐
                     │  api  (FastAPI, N workers)    │        │  worker  (python -m app.worker)│
                     │  stateless, runs as cslms_app │        │  outbox → notifications,       │
                     │  (RLS enforced)               │        │  e-mail, webhooks, SLA ticks,  │
                     └──────┬───────────────┬────────┘        │  audit sealing, retention      │
                            │               │                 └──────────────┬─────────────────┘
                            ▼               ▼                                ▼
                 ┌────────────────┐  ┌────────────┐               (same PostgreSQL, system context)
                 │ PostgreSQL 16  │  │ Valkey 8   │
                 │ RLS, triggers, │  │ rate limit,│     Object storage volume: attachments
                 │ outbox, FTS    │  │ cache      │     (served only through the authorised API)
                 └────────────────┘  └────────────┘
```

### Technology stack

| Layer | Technology |
|---|---|
| API | Python 3.12+, FastAPI 0.165, Pydantic 2, SQLAlchemy 2.0 (async), asyncpg |
| Database | PostgreSQL 16 with row-level security (RLS), Alembic migrations written as plain SQL |
| Cache / rate limit | Valkey 8 (Redis protocol), optional in development |
| Frontend | React 18, TypeScript, Vite, react-router 7. No UI framework: shared components in `frontend/src/shared/components/ui.tsx`, styles in `frontend/src/shared/styles/styles.css` |
| Web tier | nginx (`frontend/nginx.conf`): static files, security headers, reverse proxy |
| Packaging | Docker Compose (`deploy/docker-compose.yml`), Helm chart (`deploy/helm/cslms`) |
| Tests | pytest + httpx against a real PostgreSQL. Vitest for frontend units |

### Runtime containers (Docker Compose project `cslms`)

| Service | Role |
|---|---|
| `db` | PostgreSQL 16 with WAL archiving. First boot runs `deploy/postgres/init/01-roles.sh`, which creates the `cslms_owner` and `cslms_app` roles and the `cslms` database |
| `migrate` | One-shot job: `alembic upgrade head` as `cslms_owner` |
| `api` | FastAPI on port 8000 (internal only), connects as `cslms_app` |
| `worker` | Background loop (see §6) |
| `web` | nginx on port 8080, the only public entry point |
| `valkey` | Rate limiting and cache |
| `mailpit`, `mock-idp`, `objectstore`, `offsite` | Development helpers: mail catcher (:8025), test OpenID Connect provider (:8090), S3-compatible store, off-host backup copier |

---

## 2. Repository layout

```
cslms/
├── backend/
│   ├── app/
│   │   ├── main.py            FastAPI factory; every router is registered here
│   │   ├── worker.py          background worker loop
│   │   ├── cli.py             bootstrap, seed-demo, verify-audit, …
│   │   ├── models.py          SQLAlchemy models and enums (Status, WorkItemType, …)
│   │   ├── core/              cross-cutting infrastructure (see §3)
│   │   └── modules/           one package per business area (see §4)
│   ├── migrations/
│   │   ├── sql/NNNN_*.sql     the real DDL, one file per migration
│   │   ├── versions/NNNN_*.py thin Alembic wrappers that run the SQL file
│   │   └── sqlfile.py         run_sql_file() helper
│   └── tests/                 integration tests per phase + isolation + unit
├── frontend/
│   ├── src/portal/            customer SPA (served at /portal/): main.tsx + pages/
│   ├── src/workspace/         staff SPA (served at /workspace/): main.tsx, pages/ (admin in pages/admin/), components/
│   ├── src/shared/            code used by both SPAs:
│   │                          api/ (client, DTO types) · auth/ (session, invite/reset/MFA flows) ·
│   │                          components/ (UI kit, Markdown, charts, custom fields) · hooks/ · utils/ ·
│   │                          pages/ (account, dashboard, help center) · styles/
│   └── nginx.conf
├── deploy/                    docker-compose.yml, .env, helm/, postgres/init, scripts/ (backup, restore, loadtest)
└── docs/                      this guide and the design documents
```

---

## 3. Core infrastructure (`backend/app/core`)

Every module builds on these. Learn them before changing anything.

| File | What it gives you |
|---|---|
| `config.py` | `get_settings()`: all settings, read from `CSLMS_*` environment variables. `assert_safe_for_production()` refuses to start in production with development secrets |
| `db.py` | Engine, `unit_of_work(ctx)` (one session, one transaction, context bound), `bind_context()`, `elevated()` (temporary system context), `SYSTEM_CONTEXT` |
| `principal.py` | `Principal` (who is calling: kind, grants, scope), `RequestContext` (principal + db session + ip), the `Ctx` FastAPI dependency, `Principal.has(permission, org_id=…, project_id=…)` and `roles_for(…)` |
| `rbac.py` | The role and permission catalog: `PERMISSIONS`, `ROLES`. Single source of truth, also seeded into the database |
| `security.py` | Argon2id password hashing, JWT issue/decode, Fernet encryption for secrets at rest |
| `audit.py` | `audit(…)` writes an audit row and `emit(…)` writes an outbox event, both **inside the caller's transaction**. `seal()` and `verify_chain()` maintain the tamper-evident hash chain |
| `errors.py` | `AppError` subclasses mapped to RFC 9457 problem+json responses: `Unauthorized` 401, `Forbidden` 403, `NotFound` 404, `Conflict` 409, `InvalidTransition` / `PreconditionFailed` (workflow), `Unprocessable` 422. `CorrelationIdMiddleware` tags every request and response |
| `sanitize.py` | Cleans user-supplied rich text |
| `ratelimit.py` | Per-IP limits (login, webhooks), Valkey-backed when configured |
| `settings_store.py` | Runtime settings stored in the database (`system_settings`), edited from the admin console |

### 3.1 The request pipeline

Every authenticated endpoint takes `ctx: Ctx`. What happens before your handler runs:

```
HTTP request
  → CorrelationIdMiddleware             (assigns X-Correlation-ID, used in logs, errors and audit rows)
  → get_ctx dependency
       1. read Bearer token
          - "cslms_pat_…"  → service-account token, looked up by hash
          - otherwise JWT  → user id + org id (identity only, no permissions in the token)
       2. load_principal(): re-read user status, org, role grants, MFA policy from the DB
          (a suspended user or a revoked role takes effect on the very next request)
       3. if MFA is required but not enrolled → 403 except on enrolment endpoints
       4. open ONE transaction and bind the RLS context:
            app.principal_kind = customer | staff | system
            app.user_id, app.tenant_id (customers), app.staff_scope ('*' or list of org ids)
  → your handler (uses ctx.db, ctx.principal)
  → transaction commits when the handler returns; any exception rolls everything back
  → AppError → problem+json with status, detail, correlation_id, errors[]
```

Consequence: **a handler is one transaction.** The business change, its audit row and its outbox event commit or roll back together. Do not open a second session inside a handler.

### 3.2 Tenant isolation: the three walls

Nothing a developer adds may weaken these.

1. **Data model.** Every tenant row carries `organization_id`. Child tables use a composite foreign key `(ticket_id, organization_id)`, so a child cannot belong to another tenant than its parent. Triggers make `organization_id` immutable.
2. **Application.** The tenant always comes from the session, never from request input. `tickets.service.scoped_select(ctx)` adds tenant, own-ticket and project filters. Permission checks are default-deny. An object the caller may not see returns **404, not 403**, so its existence isn't revealed. Customer responses use allow-list DTOs (`CustomerTicketOut`). Request models use `extra="forbid"`.
3. **PostgreSQL RLS.** The runtime role `cslms_app` is not the table owner and has `NOBYPASSRLS`. Policies read the `app.*` settings. If the context is missing, queries match zero rows. Internal comments, internal attachments and internal custom-field values are filtered **in the database** for customer sessions.

`elevated(ctx.db)` switches the current transaction to system context for narrow internal lookups, for example SLA policy selection or a global uniqueness check. **Never return elevated query results to a client without filtering them.**

Rule from `03-database-design.md`: if a principal may write a row it may not read back (for example, a customer's own transition history), insert it **without `RETURNING`**.

---

## 4. Business modules (`backend/app/modules`)

Each module is a package with a `router.py` (HTTP) and, where the logic is large, a `service.py`. Routers are registered in `main.py`.

| Module | Responsibility | Main entry points |
|---|---|---|
| `identity` | Login, refresh-token rotation, logout, TOTP MFA; OIDC SSO (`sso.py`), SAML (`saml.py`) | `/api/v1/auth/*` |
| `admin` | Organizations, users, role grants, projects, components, environments (`router.py`); admin console and settings (`console.py`); SCIM 2.0 provisioning (`scim.py`); privacy export/erasure and data retention (`privacy.py`); service accounts and personal access tokens for CI (`service_accounts.py`) | `/api/v1/organizations`, `/users`, `/projects`, `/scim/v2/*` |
| `tickets` | Work-item intake, read projections (customer and staff views), search with facets, updates with optimistic locking, comments, hierarchy | `/api/v1/tickets/*` |
| `workflow` | The lifecycle state machine. **The only code that changes `tickets.status`** | `fsm.py`, `service.transition()` |
| `config` | Phase 7 configurability: custom fields (`fields.py`), per-project workflow rules (`workflow_rules.py`) | `/projects/{id}/fields`, `/projects/{id}/workflow`, `/tickets/{ref}/fields` |
| `triage` | Support queue and duplicate suggestions | `/api/v1/triage/queue`, `/tickets/{ref}/duplicates` |
| `sla` | Business calendars, SLA policies, clocks, pauses, escalations | `sla/service.py` (called by workflow and worker) |
| `attachments` | Upload/download through the API; optional ClamAV scan | `/api/v1/tickets/{ref}/attachments` |
| `notifications` | Outbox dispatcher, e-mail and webhook delivery, user preferences, in-app inbox | `dispatcher.py`, `delivery.py` |
| `requirements` | Technical specs, effort estimates, risk scoring | `/api/v1/tickets/{ref}/requirement`, `/estimates` |
| `ccb` | Change Control Board reviews, votes, quorum, freeze windows, emergency sign-off | `/api/v1/ccb/*` |
| `dev` | Sprints, boards (board columns map to workflow statuses) | `/api/v1/projects/{id}/sprints`, board endpoints |
| `engineering` | Backlog, time logging, CSV import (`importer.py`) | |
| `scm` | Git repositories, manual links, signed inbound webhooks (GitHub/GitLab/Gitea) that drive automatic transitions | `/api/v1/integrations/scm/{repo_id}` |
| `qa` | Test suites, cases, runs, results, JUnit/Cucumber ingest (`ingest.py`); auto-created defects | `/api/v1/test-runs/{id}/import` |
| `releases` | Releases, manifests, readiness check, release notes, regression runs, immutable deployment records | `/api/v1/releases/*` |
| `reports` | Dashboards, SLA reports, CSV/XLSX export | `/api/v1/reports/dashboard`, `/saved-searches` |
| `servicedesk` | Canned replies, CSAT surveys, knowledge base, inbound e-mail to ticket, AI assistance | `/api/v1/kb/articles`, `/api/v1/integrations/mail/*`, AI routes in `servicedesk/ai.py` |
| `platform` | Health checks, audit log read and verification | `/healthz/*`, `/api/v1/audit-logs` |

### 4.1 Roles and permissions

Permissions are `module.action` codes in `core/rbac.py`. A user's grant has a **scope**: global, organization or project. Check permissions with `ctx.principal.has("ticket.update", org_id=…, project_id=…)`.

| Role | Kind | Purpose |
|---|---|---|
| `customer_user` | customer | Submit and track own requests |
| `customer_manager` | customer | All of the organization's tickets, invite users, confirm/reopen, reports |
| `support_agent`, `support_manager` | staff | Triage, comments, assignment; manager also owns SLA |
| `solution_architect` | staff | Specs, estimates, risk, CCB vote |
| `software_engineer`, `engineering_lead` | staff | Implementation, SCM links; lead manages boards and sprints |
| `qa_engineer` | staff | Test management and verification |
| `ccb_approver`, `engineering_director` | staff | Change control votes; director has emergency sign-off |
| `release_manager` | staff | Releases and release notes |
| `system_admin` | staff | Platform administration; **no business-data read by default** |
| `auditor` | staff | Read-only access including audit logs |

Workflow transitions are authorised **by role** in the state machine (§5), not by permission code.

---

## 5. Core flow: the work-item lifecycle

### 5.1 Statuses

`new, triaged, in_analysis, pending_ccb, assigned, in_progress, blocked, waiting_for_reporter, resolved, in_verification, verified, released, closed, rejected, reopened, duplicate`

Customers never see these internal names. `fsm.py` maps them to a customer stage: Submitted, Under Review, In Progress, In Testing, Released, Closed, Declined, Duplicate, Reopened.

### 5.2 Main path

```
new ──triage──► triaged ──► in_analysis ──► pending_ccb ──CCB approves──► assigned ──► in_progress ──► resolved
  │                │   (small change: triaged ──► assigned directly)                    │    ▲              │
  │                │                                                                    ▼    │              ▼
  ├─► duplicate    ├─► rejected                                       blocked / waiting_for_reporter   in_verification
  └─► rejected     └─► waiting_for_reporter                                                                 │
                                                                                                            ▼
                         reopened ◄── (closed / released / rejected, within 14 days) ◄── closed ◄── released ◄── verified
```

The full matrix is the `TRANSITIONS` dict in `backend/app/modules/workflow/fsm.py`: `(from, to) → Rule(roles, guards, customer_visible_reason)`. **Any pair not in the table is rejected.**

### 5.3 Guards (business gates)

| Transition | Guard | Rule |
|---|---|---|
| new → triaged | `g_severity_priority` | Severity and priority must be set |
| triaged/in_analysis → assigned | `g_not_major`, `g_analysis_complete` | Risk > 50 or a breaking change must go through CCB; spec and estimates must be complete |
| pending_ccb → assigned | `g_ccb_approved` | An approved CCB review exists |
| → assigned | `g_assignee` | An active staff assignee |
| in_progress → blocked | `g_block_reason` | A blocked reason code |
| in_progress → resolved | `g_resolution` | Fix version, resolution code and a linked pull request |
| resolved → in_verification | `g_target_env` | Target environment |
| in_verification → verified | `g_separation_of_duties`, `g_passing_test` | The verifier is not the developer, and the latest test result is a pass |
| verified → released | `g_in_release` | The item is in a release manifest |
| closed/released/rejected → reopened | `g_reopen_window` | Within 14 days (`reopen_grace_days`), with justification |
| several | `g_reason` | A reason is required; for rejections and "waiting for reporter" the reason is published to the customer as a public comment |

### 5.4 What `workflow.service.transition()` does, in order

All callers use this function: the UI, bulk actions, SCM webhooks, QA ingest and deployment hooks.

1. Look up the rule for `(from, to)`. Missing → `InvalidTransition` (400) listing the allowed targets.
2. Unless the caller is a system actor (webhook bot): check that the actor's roles for this ticket's org/project intersect `rule.roles` → else 403.
3. Apply the **project workflow rules overlay** (`config/workflow_rules.enforce`). Project rules can only make things stricter: disable a transition, narrow the roles, or require a reason or custom fields.
4. Run all guards and collect the failures. Any failure → `PreconditionFailed` (422) with one entry per failed guard.
5. Apply the fields allowed for the target status (`_APPLY_FIELDS`), set the status and timestamps.
6. Append a `ticket_transitions` history row.
7. Publish a public comment if the rule says the reason is customer-visible.
8. In elevated context, update SLA clocks: pause, resume, stop, priority change, first response.
9. Open or withdraw a CCB review when entering or leaving `pending_ccb`.
10. Write the audit row `ticket.transition` and emit the outbox event `ticket.transitioned`.

All of this happens in the request's single transaction.

### 5.5 Configurability overlay (Phase 7)

Per project, administrators can:
- rename statuses for staff, for example `in_verification` shown as "UAT";
- disable transitions;
- narrow roles;
- require a reason or custom fields per transition or on entering a status.

Validation guarantees that every status can still reach closed, rejected or duplicate. Protected transitions (released → closed and the reopen paths) cannot be disabled. Rules are versioned in `workflow_schemes` / `workflow_scheme_versions` with an optimistic lock (`base_version`) and are cached for 5 seconds. **The base matrix in `fsm.py` stays the ceiling. Configuration never loosens it.**

Custom fields (`config/fields.py`) are typed definitions per project: text, long_text, number, date, select, multi_select, checkbox, url, user. Each has an audience (internal or customer) and flags for customer-editable and required-on-create. Values live in `ticket_field_values`, protected by RLS like comments. Definitions are archived, never deleted. Type and key cannot be changed once created.

---

## 6. End-to-end flows

### 6.1 Customer submits a request

```
Portal NewRequestPage
  → POST /api/v1/tickets  (TicketCreateCustomer: extra fields forbidden; custom_fields optional)
  → tickets.service.create()
       - tenant = the customer's org (from session, never from input)
       - project must be one the org subscribes to
       - key allocated from key_counters (e.g. ACME-8)
       - custom fields validated and stored (fields.apply_values)
       - SLA clock started (elevated)
       - audit "ticket.create", outbox "ticket.created"
  ← CustomerTicketOut (customer-safe fields only)
Worker: outbox → notifications for support staff in scope and a confirmation to the reporter
```

Other intake channels reach the same `create()`: inbound e-mail (`servicedesk/inbound.py`) and QA auto-defects (`qa/router.py`). They pass `enforce_required_fields=False`, because automation can't fill in required custom fields.

### 6.2 Staff triage → delivery → release

1. **Support** opens the queue (`/workspace/`, `triage/router.py`), checks the duplicate suggestions (trigram similarity), sets severity/priority and moves the item to `triaged`.
2. **Architect** writes the spec and estimates (`requirements`). The risk score decides whether the item goes to `pending_ccb`.
3. **CCB** votes (`ccb`). When quorum is met, the review is approved and the item can be `assigned`.
4. **Developer** creates a branch with the ticket key in its name. The SCM webhook moves `assigned → in_progress`. A merged pull request with green CI moves the item to `resolved`, if the fix version is set.
5. **QA** runs the tests or CI imports JUnit results (`qa/ingest.py`). A passing result recorded by someone other than the developer allows `verified`. Failed automated tests can create defects automatically.
6. **Release manager** builds the release manifest, runs the readiness check, generates release notes and records the deployment through the API or a CI hook. Recording it moves the items to `released`. Deployment records are immutable and store the commit SHA, image digest, test run IDs and the manifest hash.
7. Customer-safe notes appear in the portal (`/portal/releases`).

### 6.3 Inbound SCM webhook

```
POST /api/v1/integrations/scm/{repo_id}
  → verify HMAC signature (per-repository secret)
  → idempotency: (source, delivery_id) unique in inbound_webhook_deliveries
  → extract ticket keys from branch / commit / PR text
  → resolve keys ONLY inside the repository's project
  → upsert scm_links
  → workflow.transition(..., system_actor=True) as the scm-bot service principal
```

### 6.4 Asynchronous work: the outbox and the worker

```
Business transaction ──emit()──► outbox_events (IDs only, never content)
                                       │
            worker loop (each step in its own system-context transaction; SKIP LOCKED, safe with many workers)
              1. sla.tick            → threshold escalations (emit sla.threshold)
              2. audit seal          → hash-chain pending audit rows
              3. process_outbox      → for each event, find recipients, RE-CHECK each recipient's access,
                                       render per audience (customers get the customer-safe stage only),
                                       write notifications (UNIQUE event+user+channel) and webhook deliveries
              4. deliver_emails      → SMTP
              5. deliver_webhooks    → signed HTTPS, retries
              6. hourly retention    → privacy retention rules
```

Event types in use: `ticket.created`, `ticket.transitioned`, `comment.created`, `note.created`, `mention.created`, `attachment.created`, `ccb.review_opened`, `qa.result`, `release.released`, `sla.threshold`, `csat.low`. Only the first three can reach customers (`CUSTOMER_SAFE_EVENTS` in `dispatcher.py`).

Because events carry only IDs, a notification can never leak content the recipient isn't allowed to see. Keep it that way: **never put ticket text, notes or internal fields into an outbox payload.**

### 6.5 Authentication

- Password login → Argon2id check (unknown users get a dummy hash to equalise timing) → lockout after 5 failures.
- The access JWT lasts 15 minutes and **is held in browser memory only**. The refresh token is an HttpOnly, SameSite=Strict cookie scoped to `/api/v1/auth`. It is rotated on every use, and reusing an old one revokes the whole token family.
- `frontend/src/shared/api/api.ts` refreshes once on a 401 (single-flight) and retries.
- SSO: per-organization OIDC or SAML. When SSO is on, passwords are disabled for that organization.
- CI/CD uses service-account tokens: `Authorization: Bearer cslms_pat_…`.

---

## 7. Database and migrations

- The DDL is in `backend/migrations/sql/`, numbered 0001 to 0021. Migration 0003 has no SQL file: `versions/0003_seed_rbac.py` seeds roles and permissions from `core/rbac.py`. Each SQL file has a matching Alembic wrapper in `versions/` that calls `run_sql_file()`.
- Migrations run as **`cslms_owner`**. The application runs as **`cslms_app`**. Migrations are **one-way** (`downgrade` raises): to undo something, write a new forward migration.
- Every new table must state, in the same migration:
  1. `organization_id` and a composite foreign key to its parent, if it is tenant data;
  2. `ALTER TABLE … ENABLE ROW LEVEL SECURITY` and its policies, using the `cslms_sec` helpers (`principal_kind()`, `is_staff()`, `current_tenant()`, `can_see_org(uuid)`);
  3. `GRANT` statements for `cslms_app`, and only the verbs it needs (append-only tables get no UPDATE/DELETE).
- Use tenant-leading indexes, for example `(organization_id, created_at DESC)`. The app connection has a 5-second `statement_timeout`, and page size is capped at 100.
- See `03-database-design.md` for the table catalog and integrity rules.

---

## 8. Frontend architecture

Two SPAs built from one Vite project, sharing `src/shared`:

| App | Base path | Entry | Pages |
|---|---|---|---|
| Customer portal | `/portal/` | `src/portal/main.tsx` | Requests list, new request, request detail, release notes, help center, overview dashboard, organization (customer managers), account |
| Staff workspace | `/workspace/` | `src/workspace/main.tsx` | Triage queue, search, backlog, time, board, CCB, QA, knowledge, releases, dashboard, ticket page, admin (`workspace/pages/admin/*`), account |

Conventions:
- **API calls:** `api<T>(path, { method, json })` from `shared/api/api.ts`. Errors are thrown as `ApiError` carrying the problem+json body. Show them with `<ErrorBanner error={…} />`.
- **Data loading:** `useAsync(fn, deps)` from `shared/components/ui.tsx` returns `{ data, error, loading, reload }`.
- **Types:** shared DTO types are in `shared/api/types.ts`. Keep them in line with the Pydantic schemas.
- **Display helpers:** `shared/utils/format.ts`, for example `statusName()`, which applies project status labels.
- **Never** store tokens in localStorage or sessionStorage.
- The UI hides actions the user can't perform, but **the API is the authority**. Every rule must be enforced server-side.

---

## 9. How to extend: recipes

### 9.1 Add an API endpoint to an existing module

1. Add a Pydantic request model with `model_config = ConfigDict(extra="forbid")`.
2. Write the handler with `ctx: Ctx`. Load objects through scoped helpers (`tickets.service.resolve(ctx, ref)`) so that tenant scope and the 404 rule apply.
3. Check permission: `if not ctx.principal.has("x.y", org_id=…, project_id=…): raise Forbidden(...)`. Raise `NotFound` instead when the caller may not know the object exists.
4. Make the change, then call `audit(...)` and, if anyone should be notified, `emit(...)` with IDs only.
5. Return separate customer and staff DTOs when customers can call it.
6. Add an integration test (see §10), including a cross-tenant negative test.

### 9.2 Add a new module

1. Create `backend/app/modules/<name>/__init__.py` and `router.py` with `APIRouter(prefix="/api/v1/...", tags=["<name>"])`.
2. Register the router in `create_app()` in `backend/app/main.py`.
3. Add the tables in a new migration (§9.4).
4. Add new permissions to `PERMISSIONS` and the relevant `ROLES` in `core/rbac.py`, and seed them into the `permissions` / `role_permissions` tables in the same migration.
5. Add a page under `frontend/src/workspace/pages/` and a `<Route>` in `workspace/main.tsx`, and a portal page if customers use it.

### 9.3 Change the workflow

- **A per-project requirement** (an extra reason, a required field, a narrower role, a renamed status): this needs **no code**. Configure it in Admin → Master data → project → Workflow.
- **A new guard for everyone:** write `async def g_x(c: GuardContext) -> str | None` in `fsm.py` and add it to the relevant `Rule`. Return a human-readable message on failure, or `None` to pass.
- **A new transition or status:** add it to `Status` in `models.py`, add the database enum value in a migration, add it to `TRANSITIONS`, decide its customer stage, decide its SLA behaviour (`SLA_PAUSED_STATES` / `SLA_STOP_STATES`), and update `_APPLY_FIELDS` if it sets fields. Then update board column mapping, `workflow_rules` validation (terminal reachability) and the frontend labels. Add workflow tests for both the allowed path and the rejected path.
- **Never** write `tickets.status` anywhere except `workflow.service.transition()`.

### 9.4 Add a database migration

```
backend/migrations/sql/0022_<topic>.sql          -- DDL + RLS + GRANTs
backend/migrations/versions/0022_<topic>.py      -- revision = "0022", down_revision = "0021",
                                                 -- upgrade(): run_sql_file("0022_<topic>.sql")
                                                 -- downgrade(): raise NotImplementedError("one-way migration")
```

Apply it with `docker compose -p cslms run --rm migrate`, or rebuild with `up -d --build`. The test suite migrates a fresh database on every run.

### 9.5 Add a notification

1. `emit(ctx.db, event_type="<area>.<event>", aggregate_type=…, aggregate_id=…, organization_id=…, payload={ids only})` in the business transaction.
2. In `notifications/dispatcher.py`: decide the recipients, render the text per audience, and add the event to `CUSTOMER_SAFE_EVENTS` only if customers may receive it.
3. If users can opt out, add it to the notification preferences.

### 9.6 Add an integration (inbound webhook)

Follow the `scm` pattern: authenticate the sender with a signature or token, enforce idempotency with a unique delivery ID, resolve objects only inside the integration's own project or tenant, and act through the normal services (`workflow.transition(..., system_actor=True)`), never through direct table writes. Rate-limit the endpoint (`core/ratelimit.py`).

---

## 10. Testing

```bash
docker start cslms-test-pg              # PostgreSQL for tests on port 5433 (create it once: see README)
cd backend
.venv/Scripts/python -m pytest -q       # Linux/macOS: .venv/bin/python
.venv/Scripts/python -m ruff check app migrations tests
cd ../frontend && npx vitest run && npm run build
```

How the harness works (`tests/conftest.py`):
- It drops and re-creates the `cslms_test` database, migrates it as the owner, and runs the API **as `cslms_app`**, so RLS is really exercised.
- Session fixtures: `world` (seeded orgs, projects, users such as `alice` (customer), `bob` (other tenant), `agent`, `dev`, `architect`, `admin`), `client` (httpx against the app), `h("<user>")` (auth headers), `owner` (asyncpg connection as the owner, for assertions that bypass RLS).
- Async tests need `pytestmark = pytest.mark.asyncio(loop_scope="session")`.
- Tests share one database across the session. Clean up what you create (for example, archive custom fields in a `finally:` block), and filter shared tables such as the outbox by your own ticket key.

Every feature should test: the happy path, a forbidden role, **another tenant getting 404**, a customer not seeing internal data, and the audit row being written. `test_security_isolation.py` is the reference for isolation tests.

Current baseline: 132 backend and 16 frontend tests, all passing.

---

## 11. Local development

| Task | How |
|---|---|
| Full stack | `cd deploy && docker compose -p cslms up -d --build`, then open http://localhost:8080/portal/ or /workspace/ |
| Demo logins | `admin@`, `agent@`, `alice@`, `andy@demo.example.com`; password set by `seed-demo` |
| API docs | http://localhost:8080/api/docs (not in production) |
| Frontend hot reload | `cd frontend && npm run dev` → http://localhost:5173 (proxies `/api` to :8000) |
| API outside Docker | `uvicorn app.main:app --reload` with the `CSLMS_*` variables pointing at a database |
| Worker outside Docker | `python -m app.worker` |
| Mail catcher | http://localhost:8025 (`--profile dev`) |
| Database with DBeaver/psql | `docker-compose.override.yml` publishes the DB on `127.0.0.1:5434`. Log in as `cslms_owner` to browse all data (this bypasses RLS: be careful with writes) or as `cslms_app` to see what the app sees |
| Logs | `docker compose -p cslms logs -f api worker` (correlation IDs connect them to client errors) |

---

## 12. Rules that must not be broken

1. One request = one transaction. The business change, audit and outbox commit together.
2. The tenant comes from the session, never from input. Cross-tenant access returns 404.
3. Only `workflow.service.transition()` changes ticket status.
4. Project configuration can only make the workflow stricter, never looser.
5. Outbox payloads carry IDs only. Recipients are re-checked when the notification is sent.
6. Customer responses use allow-list DTOs. Internal fields, notes and values are also filtered by RLS.
7. Audit logs, CCB votes, deployments and transition history are append-only.
8. Every new table gets RLS and minimal grants in the same migration.
9. Migrations are forward-only.
10. Secrets come from the environment. Production refuses development defaults.

---

## 13. Known issues and open items (as of 25 Nov 2026)

| Item | Detail |
|---|---|
| Webhook delivery retry fails | The worker logs `inconsistent types deduced for parameter $1` every poll on `UPDATE webhook_deliveries SET attempts = $1, …` in `notifications/delivery.py`. Failed webhook deliveries are not recorded or retried. Fix: cast the parameters explicitly in that statement and add a test with a failing webhook target |
| Admin gets 403 on environments | `GET /api/v1/projects/{id}/environments` returns 403 for `system_admin`. Check the permission used against `project.manage` |
| Not built in Phase 7 | Import/export of custom fields; renaming customer-facing stages (they stay fixed) |
| DBeaver timezone | Clients that send the legacy timezone name `Asia/Calcutta` are rejected by the server. Set the client JVM option `-Duser.timezone=Asia/Kolkata` |
