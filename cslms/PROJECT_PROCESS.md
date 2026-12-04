# CSLMS Project Process

**Audience:** developers and technical leads who need to understand how CSLMS works end to end: the business processes, how a request travels through the system, and the conventions the team follows.

Read [ARCHITECTURE.md](ARCHITECTURE.md) first for the components. Exact rules (guards, roles, extension recipes) are in [docs/09-developer-guide.md](docs/09-developer-guide.md).

---

## 1. Overall application workflow

A customer request becomes a **work item** (ticket). Every work item follows one lifecycle, enforced by the state machine in `backend/app/modules/workflow/fsm.py`.

```
 Customer           Support          Architect / CCB          Engineering          QA             Release mgr
 ────────           ───────          ───────────────          ───────────          ──             ───────────
 submits  ─► new ─► triaged ─► in_analysis ─► pending_ccb ─► assigned ─► in_progress ─► resolved ─► in_verification
 request            (sets severity        (spec, estimate,     (CCB vote;     (branch/PR       (fix version,    (tests run;
                     & priority)          risk score)          small changes   linked via       PR, resolution)  verifier ≠
                                                               skip CCB)       SCM webhook)                      developer)
                                                                                                                     │
 customer sees ◄── closed ◄── released ◄── verified ◄────────────────────────────────────────────────────────────────┘
 release notes                (item is in a release manifest; deployment recorded)
```

Side paths: `duplicate`, `rejected`, `blocked`, `waiting_for_reporter`, and `reopened` (within 14 days of closing, with a justification).

**Customers never see internal status names.** They see a stage: Submitted, Under Review, In Progress, In Testing, Released, Closed, Declined, Duplicate or Reopened.

## 2. Business processes and user flows

### 2.1 Onboarding
1. An administrator runs `python -m app.cli bootstrap` once. It creates the internal (vendor) organisation and the first platform admin.
2. In Workspace → Admin, the admin creates customer organisations and projects, and subscribes organisations to projects.
3. Users are invited by e-mail and accept through `/accept-invite`, where they set a password. Users can also be provisioned through SCIM or signed in through SSO.
4. A customer manager can invite colleagues from their own organisation (Portal → My organization).

### 2.2 Customer request (portal)
1. The customer opens `/portal/` → New request and picks a project, a type (request/defect/enhancement/incident) and a title, plus any custom fields the project defines.
2. Knowledge-base articles that match the title are suggested before submission, so the customer may find an answer without a ticket.
3. On submit, the request gets a key such as `ACME-8` and the SLA clock starts. Support is notified, and the customer gets a confirmation.
4. The customer follows progress, adds comments and attachments, and confirms or reopens the request after resolution. They can rate the service (CSAT).

Other ways in: **e-mail-to-ticket** (`servicedesk/inbound.py`) and **automatic QA defects** (`qa/`).

### 2.3 Staff delivery (workspace)

| Step | Who | Where | What happens |
|---|---|---|---|
| Triage | Support agent | Queue page | Review duplicate suggestions, set severity and priority → `triaged` |
| Analysis | Solution architect | Ticket page → Analysis | Write the spec and estimates; a risk score above 50 or a breaking change → `pending_ccb` |
| Change control | CCB approvers | CCB page | Vote; when quorum is reached, the item can be `assigned` |
| Planning | Engineering lead | Backlog, Board | Sprints, ranking, epics → stories → tasks |
| Build | Developer | Git host | A branch named with the ticket key moves it to `in_progress`; a merged PR with green CI moves it to `resolved` |
| Verify | QA engineer | QA page / CI | Test results are recorded or imported (JUnit); a pass recorded by someone other than the developer → `verified` |
| Release | Release manager | Releases page | Build the manifest, run the readiness check, write release notes, record the deployment → `released` |
| Close | Customer / support | Portal / Workspace | `closed`; reopenable for 14 days |

### 2.4 SLA management
SLA policies (per project and priority) and business calendars define response and resolution targets. Clocks pause in states such as `waiting_for_reporter` and stop at resolution. The worker checks thresholds every 30 seconds and raises escalations.

### 2.5 Reporting and administration
- Dashboards, SLA reports and CSV/XLSX exports (`reports`), each limited to what the caller is allowed to see.
- Admin console: users, roles, master data, per-project custom fields and workflow rules, integrations (SCM, webhooks, Slack/Teams), SSO, SCIM, privacy (data export and erasure), and retention.

## 3. Frontend-to-backend request and response flow

```
1. Page calls api<T>("/api/v1/tickets", { method: "POST", json: body })        shared/api/api.ts
2. Browser → nginx (/api/) → uvicorn → FastAPI
3. CorrelationIdMiddleware assigns X-Correlation-ID
4. Route dependency Ctx (core/principal.py):
     a. read the Bearer token: "cslms_pat_…" = service account, otherwise a JWT
     b. load_principal(): re-read user status, organisation, role grants and MFA policy from the DB
     c. MFA required but not enrolled → 403 (except on the enrolment endpoints)
     d. open ONE database transaction and bind the RLS context (kind, user, tenant, staff scope)
5. Handler validates input (Pydantic; extra fields forbidden), checks permissions, calls services
6. Business change + audit row + outbox event are written in that same transaction
7. Handler returns → transaction COMMITS → JSON response (customer-safe DTO for customers)
   Any exception    → transaction ROLLS BACK → problem+json error
8. Later, the worker picks up the outbox event and sends notifications, e-mails and webhooks
```

## 4. Authentication and session management

| Moment | What happens |
|---|---|
| Page load | `AuthProvider` (`shared/auth/auth.tsx`) calls `POST /api/v1/auth/refresh`. If the HttpOnly cookie is valid, it gets an access token, then loads `GET /api/v1/auth/me` (profile and permissions) |
| Sign in | `POST /auth/login` with e-mail, password and an optional TOTP code → access token (in memory) + rotated refresh cookie |
| Each API call | `Authorization: Bearer <access token>` |
| Token expires (15 min) | The API returns 401 → `api()` refreshes **once** (shared by concurrent calls) and retries the call |
| Refresh token reused | The server revokes the whole token family, which signs the user out everywhere |
| Sign out | `POST /auth/logout` revokes the refresh token and clears the cookie |
| MFA | Can be required per organisation; users enrol via `/auth/mfa/setup` and `/auth/mfa/verify` |
| SSO | `/api/v1/auth/sso/*` (OIDC) or `/auth/saml/*`; once SSO is on, password login is disabled for that organisation |

Tokens are never written to localStorage or sessionStorage.

## 5. API handling and error management

- **Error shape:** RFC 9457 problem+json, for example `{"status": 422, "title": "...", "detail": "...", "correlation_id": "...", "errors": [...]}`.
- **Status codes:**

  | Code | Meaning |
  |---|---|
  | 400 | Invalid workflow transition (the response lists the allowed targets) |
  | 401 | Not signed in |
  | 403 | Signed in but not permitted |
  | 404 | Not found, **or not visible to you** (tenant isolation never reveals that something exists) |
  | 409 | Conflict, for example an optimistic-lock version mismatch |
  | 422 | Validation error or failed workflow guard (one entry per failed guard) |
  | 429 | Rate limited |

- **Frontend:** `ApiError` carries the problem body. `<ErrorBanner error={…} />` shows the message and the correlation ID, which users can quote to support.
- **Backend:** raise `AppError` subclasses from `core/errors.py` (`NotFound`, `Forbidden`, `Conflict`, `Unprocessable`, `InvalidTransition`, `PreconditionFailed`) rather than building responses by hand.
- **Logs:** every log line and audit row carries the correlation ID.

## 6. Data flow between modules

| Flow | Path |
|---|---|
| Status change | Any caller (UI, bulk action, SCM webhook, QA import, deployment hook) → `workflow.service.transition()` → guards → history row → SLA update → CCB open/withdraw → audit + outbox |
| Notifications | Business code calls `emit(event, ids only)` → `outbox_events` → worker `process_outbox` → re-checks each recipient's access → in-app notification, e-mail, webhook |
| SCM | Git host → `POST /api/v1/integrations/scm/{repo_id}` → HMAC check → idempotency check → ticket keys found in branch/commit/PR → `scm_links` + transition (as the `scm-bot` system actor) |
| QA | CI → `POST /api/v1/test-runs/{id}/import` (service token) → results → optional automatic defects → verification guard |
| Release | Manifest → readiness check → deployment record (immutable: commit SHA, image digest, test runs) → items move to `released` → release notes in the portal |
| Audit | Every change → `audit_log` row → the worker seals rows into a hash chain → `python -m app.cli verify-audit` checks the chain |

**Worker cycle** (`backend/app/worker.py`, every 2 s; each step in its own transaction):
1. SLA tick
2. Audit sealing
3. Outbox dispatch
4. E-mail delivery
5. Webhook delivery
6. Data retention (hourly)

## 7. Development processes and conventions

### Branching and commits
- `main` holds the current release candidate. Do feature work on a branch and merge it through a pull request.
- Commit messages: a short imperative summary line, then the reason for the change.

### Rules that must not be broken
1. One request is one transaction: the business change, audit row and outbox event commit together.
2. The tenant always comes from the session, never from request input. Cross-tenant access returns 404.
3. Only `workflow.service.transition()` changes a ticket's status.
4. Project configuration can only make the workflow stricter.
5. Outbox payloads carry IDs only.
6. Customer responses use allow-list DTOs.
7. Audit logs, CCB votes, deployments and transition history are append-only.
8. Every new table gets RLS and minimal grants in the same migration.
9. Migrations are forward-only (`downgrade` raises).
10. Secrets come from the environment. Production refuses development defaults.

### Adding things
Recipes for a new endpoint, module, migration, notification, integration or workflow change are in [docs/09-developer-guide.md §9](docs/09-developer-guide.md).

### Naming
- Backend: `snake_case` modules. Each business area is a package under `app/modules/<area>/` with `router.py` and, when needed, `service.py`.
- Frontend: route-level components go in `pages/` as `XxxPage.tsx`; reusable pieces go in `components/`; hooks are `useXxx.ts`; plain helpers are camelCase.
- Migrations: `NNNN_<topic>.sql` with a matching `versions/NNNN_<topic>.py`.

### Quality gates (run before every pull request)

```bash
cd cslms/backend
.venv/Scripts/python -m pytest -q          # needs the test PostgreSQL (STARTUP_GUIDE.md §3.4)
.venv/Scripts/python -m ruff check app migrations tests
cd ../frontend
npm run typecheck && npm test && npm run build
```

Each feature's tests should cover the happy path, a forbidden role, **another tenant getting 404**, a customer not seeing internal data, and the audit row being written.
