# CSLMS — Architecture (Phase 0 proposal)

Status: **Proposed. Awaiting approval.** Nothing below is implemented. Version numbers are proposals checked against package registries on 4 Nov 2026 (see `license-register.md`) and will be pinned in Phase 1 lockfiles.

## 1. Architectural drivers

| Driver | Source | Architectural consequence |
|---|---|---|
| Strict tenant isolation in every channel | §2.3, §3.2, NFR-SEC-01, MP | One central authorization service + scoped query primitives; DB-level Row-Level Security as a second wall; customer and staff projections; separate customer UI bundle. |
| 100% FOSS, self-hosted, offline-capable | §1, §10, MP-01 | No SaaS, CDN or telemetry. All assets vendored. PostgreSQL-centric design keeps moving parts few. |
| Configurable workflows/approvals with immutable history | §5.4, FR-CHG | Metadata-driven, versioned workflow engine built in-house (no FOSS engine fits without a paid tier or code-defined states, see ADR-0012). |
| Reporting as first-class, permission-aware | §7, MP | Query AST → whitelisted field registry → compiled ORM query that always passes through the same scope filter. Reporting replica/schema with RLS. |
| Auditability & tamper evidence | FR-AUD | Append-only audit table with DB-enforced immutability + hash chain. |
| Small/medium on-prem operations teams | §10.3 | Modular monolith, Docker/Podman Compose, single-host pilot, horizontal scale of stateless web/worker later. |

## 2. System context

```mermaid
flowchart LR
  subgraph Users
    C[Customer users<br/>Requester / Approver / Org Admin]
    S[Internal staff<br/>Support, PO, Dev, QA, RM, PM, CSM, Auditor, Admins]
  end
  subgraph CSLMS["CSLMS (self-hosted)"]
    P[Reverse proxy<br/>Nginx, TLS]
    W[Web/API app<br/>Django + DRF, gunicorn]
    WK[Workers<br/>Celery]
    SC[Scheduler<br/>celery beat]
    DB[(PostgreSQL<br/>primary)]
    RDB[(PostgreSQL<br/>reporting replica / schema)]
    Q[(Valkey<br/>broker + rate-limit cache)]
    FS[(Private file store<br/>volume or S3-compatible FOSS)]
    AV[ClamAV clamd<br/>optional]
  end
  IdP[Optional IdP<br/>Keycloak / any OIDC/SAML]
  SMTP[SMTP relay]
  GIT[Optional Git/CI<br/>Forgejo, GitLab CE, Jenkins…]
  BI[Optional BI<br/>Apache Superset]
  MON[Optional Prometheus /<br/>Alertmanager]

  C -->|HTTPS| P
  S -->|HTTPS| P
  P --> W
  W --> DB
  W --> Q
  W --> FS
  WK --> DB
  WK --> Q
  WK --> FS
  WK --> AV
  SC --> Q
  WK --> SMTP
  W <-->|OIDC/SAML| IdP
  GIT -->|signed webhooks| P
  WK -->|signed outbound webhooks| GIT
  BI -->|read-only, RLS role| RDB
  DB -. streaming replication / logical views .-> RDB
  MON -->|scrape /metrics| W
```

Trust boundaries: (1) the internet and the proxy, (2) the proxy and the app, (3) the app and its data stores (private network only), (4) outbound integrations, (5) the reporting/BI consumer and the reporting DB.

## 3. Modular monolith: module boundaries

One Django project, one deployable image, with these Python packages (Django apps). The **dependency direction is downward only**. `import-linter` contracts in CI enforce it (MP-13).

| Layer | Module (package) | Code | Owns |
|---|---|---|---|
| 0 Kernel | `platform_core` | CORE | Base models (UUID PK, timestamps, soft delete), request context (principal, tenant scope, correlation ID), error model, ID allocator, outbox, domain-event bus, clock abstraction |
| 1 Security | `identity_access` | IAM | Users, credentials, MFA, sessions, API tokens/service accounts, IdP connections, role definitions, role assignments, access grants, terms acceptance |
| 1 Security | `access_policy` | AZ | **The** authorization engine: `authorize()`, `scope_queryset()`, field-visibility projection, explain/effective-access. No other module decides access. |
| 1 Security | `audit_compliance` | AUD | Append-only audit events, security events, hash chain, verification CLI |
| 2 Org | `organizations_customers` | ORG | Organizations (tenants), contacts, branding, service agreements (contract tier) |
| 2 Org | `catalog` | CAT | Products, versions/components, projects, teams, queues, environments |
| 3 Engine | `workflow_engine` | WF | Workflow definitions/versions, states, transitions, guards, validators/actions registry, transition history, automation rules |
| 4 Domain | `work_items` | WI | Work item, types, field definitions & values, comments/notes, attachments, links, watchers, revisions |
| 4 Domain | `approvals_change_control` | APR | Approval policies/matrices, approval requests/steps, decisions, delegation, impact assessment, emergency change |
| 4 Domain | `support_sla` | SLA | Queues/routing rules, business calendars, SLA policies, clocks, pause intervals, escalations, canned replies |
| 4 Domain | `requirements_backlog` | REQ | Requirement extension, scoring models, ranking, milestones, baselines |
| 4 Domain | `development` | DEV | Tasks, boards/iterations, estimates/work logs, code-review checklist, SCM/CI artefact links |
| 4 Domain | `qa_test_management` | QA | Test case extension + revisions, suites, runs, results, evidence, waivers |
| 4 Domain | `release_management` | REL | Release extension, readiness checklist, deployments, release notes generator |
| 4 Domain | `knowledge_base` | KB | Articles, versions, targeting |
| 5 Cross-cutting | `notifications` | NTF | Templates (versioned), recipient resolution, preferences, delivery attempts, digests |
| 5 Cross-cutting | `search_reporting` | RPT/SRCH | Field registry, query AST compiler, saved queries, dashboards, metrics, exports, scheduled reports |
| 5 Cross-cutting | `integrations` | INTEG | Inbound/outbound webhooks, Git/CI adapters, calendar feed, API version routing |
| 6 Admin | `administration` | ADM | Config bundles import/export, data import, retention/legal hold, data-quality jobs, maintenance mode |

Rules:

* Domain modules talk to each other **through service functions and domain events**, never by writing another module's tables.
* Cross-cutting modules subscribe to domain events, delivered in-process after commit and durably via the transactional **outbox** for async work.
* HTTP views and serializers are thin. Business rules live in `services.py` per module. Every mutating service runs in `transaction.atomic()`.
* `access_policy` is imported by every module. It depends only on kernel + IAM + ORG/CAT. Domain modules *register* resource policies with it (e.g. `WorkItemPolicy`). They never bypass it.

## 4. Request and data flow

### 4.1 Synchronous request

```mermaid
sequenceDiagram
  participant B as Browser (portal or workspace bundle)
  participant N as Nginx
  participant A as Django/DRF
  participant Z as access_policy
  participant D as PostgreSQL
  B->>N: HTTPS + session cookie + CSRF token
  N->>A: proxy (adds X-Request-ID if absent)
  A->>A: middleware: authenticate, load Principal, correlation ID
  A->>D: BEGIN; SET LOCAL cslms.principal / cslms.tenant_scope (for RLS)
  A->>Z: authorize(principal, action, resource-type)
  A->>Z: scope_queryset(principal, action, qs)
  Z-->>A: filtered queryset (tenant ∩ grants ∩ visibility ∩ not deleted)
  A->>D: SELECT … LIMIT/OFFSET (filter applied before count & paging)
  A->>A: project via audience serializer (customer vs staff)
  A->>D: INSERT audit_event / outbox (if mutation) ; COMMIT
  A-->>B: JSON (problem+json on error, same 404 for "missing" and "forbidden")
```

### 4.2 Asynchronous work

1. A service writes business rows **and** an `outbox_event` row in the same transaction.
2. An on-commit hook enqueues a Celery task carrying the outbox ID. A periodic sweeper re-enqueues anything not dispatched, so a broker outage cannot lose events.
3. Workers load the outbox row, **re-establish the principal context** of the actor, or of each recipient for notifications and reports, and call the same services and policies. Results and attempts are stored in PostgreSQL. Valkey only holds transient queue messages.
4. Every task is idempotent on `(outbox_id, handler)`, with a unique constraint on the handler-execution table.

### 4.3 Files

Upload goes through the API: size limit, magic-byte type check against the allowlist, SHA-256 checksum, and storage under a random key in the private store, marked `PENDING_SCAN` when scanning is enabled. A worker scans with clamd and marks the file `CLEAN` or `QUARANTINED`. Download goes `GET /api/v1/attachments/{id}/content`: the app checks policy and visibility, writes an audit entry for sensitive files, and returns `X-Accel-Redirect` to an `internal` Nginx location. No public or guessable file URLs exist. The response sets `Content-Disposition: attachment` and `nosniff`.

### 4.4 Reporting path

```
Query JSON (AST) ──validate against Field Registry (fields, operators, visibility class)
                 ──compile to Django ORM Q objects (no raw SQL from users)
                 ──apply scope_queryset(principal) BEFORE aggregation
                 ──execute on reporting DB alias with statement_timeout + row cap
                 ──project/mask fields per principal
                 ──interactive result | async export job | scheduled job (re-evaluated as each recipient)
```

## 5. Deployment topology

### 5.1 Pilot: single host, Compose

| Container | Image base (proposed) | Exposed | Notes |
|---|---|---|---|
| `proxy` | `nginx` (Debian-based, official) | 443 (80→443) | TLS from operator-supplied certs or an internal CA. ACME optional. |
| `web` | `python:3.13-slim-trixie` (or 3.14, D-017) multi-stage, non-root | internal | gunicorn (WSGI). SPA static bundles served by Nginx. |
| `worker` | same image | – | Celery worker(s), separate queues: `default`, `notifications`, `exports`, `sla` |
| `scheduler` | same image | – | celery beat with DB-backed schedule (django-celery-beat) |
| `db` | `postgres:18` (D-017) | internal | Data volume. WAL archiving via pgBackRest. |
| `valkey` | `valkey/valkey:9` | internal | `requirepass`/ACL. No persistence required. |
| `clamav` | `clamav/clamav` | internal | Optional profile |
| `mailpit` | `axllent/mailpit` | internal | **dev/test only** |
| `backup` | restic + pgBackRest sidecar | – | Encrypted, off-host repository |

Networks: `edge` (proxy only) and `backend` (internal: no published ports for db/valkey/files).

### 5.2 Scale-out (later, if load justifies)

Several `web`/`worker` replicas behind the proxy. PostgreSQL streaming replica as the reporting DB. S3-compatible FOSS object store (SeaweedFS, Apache-2.0; Garage, AGPL-3.0, used unmodified as a separate service; or Ceph RGW). No Kubernetes requirement. Helm charts could come later.

### 5.3 Non-container option

Documented systemd units on Debian 13 / RHEL-compatible distributions: gunicorn, celery worker/beat, Nginx, distro PostgreSQL and Valkey packages. Supported as "documented, CI-smoke-tested on Debian" only (D-019).

### 5.4 Environments

`dev` (Compose, synthetic seed, Mailpit) → `ci` (ephemeral) → `staging` (prod-like, anonymised data) → `production`. Configuration comes only from environment variables and secret files (`*_FILE` convention). `.env.example` contains placeholders only.

## 6. Frontend architecture

* One TypeScript monorepo (`frontend/`) with **two separately built entry points**:
  * `portal`: the customer experience. Its bundle contains no internal routes, components or API client code for internal-only endpoints (MP-15, D-016).
  * `workspace`: the internal staff experience.
  * `shared`: design system, API client generated from OpenAPI, i18n, a11y primitives.
* React 19, Vite, React Router, TanStack Query (server state), TanStack Table (headless tables with saved views), react-hook-form + zod (forms; server remains authoritative), react-aria-components (accessible primitives), Apache ECharts (charts), react-querybuilder (query-builder UI emitting our AST), dnd-kit (boards), i18next.
* Nginx serves the correct bundle per host or path: `portal.example` → portal, `/w/` or `work.example` → workspace. The workspace bundle sits behind an auth check, but is **not** a security boundary. All enforcement is server-side.
* No CDN: fonts (Inter, OFL) and icons (Lucide, ISC) are bundled.

## 7. Backend cross-cutting design

| Concern | Design |
|---|---|
| Authentication | django-allauth (local, MFA TOTP + WebAuthn, OIDC, SAML) behind an IAM facade. DB-backed sessions so they can be revoked. Opaque API tokens: random 256-bit, stored as SHA-256 hash, scoped, expiring. |
| Authorization | `access_policy` (ADR-0006) + PostgreSQL RLS (ADR-0005) |
| Validation | DRF serializers with explicit field lists. Server-owned fields are read-only. Custom-field values are validated by the field-definition type. |
| Errors | RFC 9457 `application/problem+json` with `correlation_id`. Unauthorized and nonexistent objects both return the same 404 body. |
| API | `/api/v1`, cursor pagination (max page size 200), OpenAPI 3.1 via drf-spectacular, deprecation header policy |
| Rate limiting | Valkey-backed limits per IP and per principal on login, reset, search, export and token endpoints. Plus Nginx `limit_req`. |
| Security headers | CSP (django-csp, nonce-based, no inline/eval), HSTS, frame-ancestors none, Referrer-Policy, Permissions-Policy |
| Logging | structlog JSON. Scrubbing processor for secrets/PII keys. Correlation ID on every line. No request bodies. |
| Metrics | prometheus-client `/metrics` on an internal port or behind auth. Business metrics include queue depth, outbox lag, SLA job lag and notification failures. |
| Health | `/healthz` (process) and `/readyz` (DB, broker, storage reachable, migrations applied) |
| Time | All timestamps `timestamptz` UTC. The business-calendar engine works in the calendar's IANA timezone (zoneinfo). The clock is injectable for deterministic tests. |
| i18n | Django + i18next. English first. All strings externalised. |
| Search | PostgreSQL FTS (`tsvector` + GIN) and `pg_trgm` for similarity/autocomplete. Comment search indexes are split by visibility. |

## 8. Key trade-offs

| Decision | Chosen | Rejected / deferred | Why |
|---|---|---|---|
| Monolith vs microservices | Modular monolith | Microservices | No independent scaling or team-boundary requirement. Cross-module transactions (approval + audit + outbox) are far simpler in one DB. |
| Tenant model | Shared DB + tenant column + app policy + RLS | Schema-per-tenant (django-tenants), DB-per-tenant | Internal staff routinely work across customers, and cross-tenant reporting is required. Schema-per-tenant makes that and migrations painful. DB-per-tenant remains possible as a *separate deployment* for contractual isolation (D-004). |
| Workflow engine | In-house, metadata-driven | Viewflow (its PRO edition is commercial), django-fsm (code-defined states), Camunda/Flowable (JVM, edition boundaries, heavy) | Requirements need admin-configurable, versioned definitions with approval binding. That is a modest, testable engine in our own code. |
| Search | PostgreSQL FTS | OpenSearch (Apache-2.0, heavy JVM), Meilisearch (edition boundary to verify) | Keeps permission filtering in the same SQL statement. That is the strongest guarantee against search leaks. |
| Queue | Celery + Valkey + PostgreSQL outbox | Procrastinate (PostgreSQL-only, MIT) | Celery is the mature default the Master Prompt suggests. The outbox removes the durability weakness. Procrastinate stays a documented fallback if the organization wants one component fewer (D-006). |
| Object store | Filesystem volume (pilot) | MinIO | MinIO Community moved to maintenance mode, source-only, late 2025. Not adopted. |
| BI | Built-in reporting; Superset optional | Grafana as BI, Metabase (AGPL, and its paid edition carries row-level permissions) | The core must stand alone. Superset is Apache-2.0 and can sit on an RLS-protected reporting role. |
