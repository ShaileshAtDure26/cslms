# CSLMS — System Architecture (as built, Phase 1)

Governing spec: v2.0-FINAL. Deviations and their reasons: `01-spec-revalidation.md`.

## 1. Shape: modular monolith

There is one deployable API image with modules separated by package. Phase 0 ADR-0001 is retained. No requirement justifies microservices: there is no independent scaling need and no separate team ownership. Approval, audit and outbox writes must commit in one transaction.

```
                   ┌─────────────────────── CSLMS API (FastAPI, stateless, N replicas) ───────────────────────┐
 Portal SPA  ──►   │  CorrelationId MW → problem+json errors (SEC-10)                                           │
 Workspace SPA ─►  │  get_ctx: JWT → reload user+grants (system ctx) → Principal → bind RLS GUCs (per tx)      │
 Git/CI hooks ──►  │                                                                                            │
                   │  modules/                                                                                  │
                   │    identity   auth, refresh rotation, TOTP MFA                     (PORT-01, AUTH-02)      │
                   │    admin      orgs, users, role grants, projects, components       (SEC-01, DATA-*)        │
                   │    tickets    intake, projections, search, comments/notes          (PORT, TRI, COM, REP)   │
                   │    workflow   FSM matrix + guards; the only status writer           (WF-01..08, SEC-T10)    │
                   │    platform   health, audit read/verify                             (NFR-03, SEC-07)        │
                   │    [P2] sla, notifications   [P3] requirements, ccb, dev/scm   [P4] qa, releases, reports  │
                   │  core/  config · db (context binding) · rbac catalog · security · audit+outbox · sanitize │
                   └──────────────┬─────────────────────────────────────────────┬───────────────────────────────┘
                                  │ cslms_app (NOBYPASSRLS, not owner)           │
                         ┌────────▼─────────┐   ┌──────────────┐   ┌─────────────▼────────────┐
                         │ PostgreSQL 16    │   │ Valkey 8     │   │ Object store (local vol / │
                         │ RLS · triggers · │   │ cache, rate  │   │ S3-compatible), served    │
                         │ outbox · FTS     │   │ limit, wakeup│   │ only via authorised API   │
                         └──────────────────┘   └──────────────┘   └──────────────────────────┘
                         Worker process (P2): drains outbox_events → notifications/webhooks, SLA ticks
```

## 2. Tenant isolation: three walls

| Wall | Mechanism | Where |
|---|---|---|
| 1. Data model | Every tenant row carries `organization_id`. Child rows use composite FK `(ticket_id, organization_id)` so a child can never disagree with its parent. A trigger makes `organization_id` immutable. Duplicate and parent links are trigger-checked to stay within the tenant or point at internal items. | `0001_schema.sql` |
| 2. Application policy | `Principal` is rebuilt from the DB each request. Customer tenant comes from the session, never from input. `scoped_select()` adds tenant, own-ticket and project filters. Permissions are default-deny and scope-aware (`Principal.has`). Object denials are a uniform 404. Customer DTOs are allow-lists. Inputs are `extra=forbid`. | `core/principal.py`, `modules/tickets/service.py` |
| 3. PostgreSQL RLS | Runtime role `cslms_app` is neither owner nor `BYPASSRLS`. Each transaction sets `app.principal_kind`, `app.tenant_id` and `app.staff_scope` via `set_config(...,true)`. Missing context matches zero rows. Internal notes and attachments are filtered **in the engine** for customer sessions. | `0002_security.sql`, `core/db.py` |

`elevated()` switches the current transaction to `system` context for narrow internal lookups, such as the global e-mail uniqueness check. Its results are never returned to clients unfiltered.

## 3. Workflow

`modules/workflow/fsm.py` holds the §4 matrix as data: `(from, to) → Rule(roles, guards)`. `transition()` is the only writer of `tickets.status`. It runs in one transaction: lock the row, check the edge exists, check role ∩ scope, run guards, apply fields and timestamps, append history, audit and an outbox event.

Guards implemented in Phase 1 against the full schema:

| Guard | Requirement |
|---|---|
| Severity + priority before triage | TRI-02 |
| Risk > 50 or breaking change cannot skip CCB | REQ-05 |
| Spec complete + estimates before CCB/assign | REQ-01/02/04 |
| Approved CCB review | CCB-02 |
| Active staff assignee | §4 |
| Blocked needs a reason code | SLA-02 |
| Resolved needs fix version + resolution code + linked PR | DEV-05 |
| Verification needs a target env | §4 |
| SoD + latest passing test by a non-developer | WF-06, QA-06/07 |
| Released needs release-manifest membership | REL-01 |
| Reopen within 14 days with justification | WF-05 |

## 4. Identity and sessions

* Argon2id password hashes. Unknown accounts get a dummy hash so timing doesn't reveal them. Lockout after 5 failures.
* Access JWT (HS256, 15 min) carries identity only. Authorisation data is re-read per request, so suspension takes effect immediately.
* Refresh tokens are opaque, stored as SHA-256 and rotated on every use. Reuse of a rotated token revokes the whole family.
* TOTP MFA. Secrets are Fernet-encrypted at rest.
* External OIDC (Keycloak or a customer IdP) plugs in at Phase 2 (F-15).

## 5. Audit

`audit_logs` is append-only through three layers: the runtime role has no UPDATE/DELETE privilege, a trigger raises on UPDATE/DELETE/TRUNCATE, and a SHA-256 hash chain is computed **in the database**. `GET /api/v1/audit-logs/verify` and `python -m app.cli verify-audit` recompute the chain. Tampering done by disabling triggers is still detected (tested).

## 6. Async work (outbox)

Business transactions insert `outbox_events` rows that carry IDs only (NOT-02). The Phase 2 worker drains them under `FOR UPDATE SKIP LOCKED`, re-reads content under the **recipient's** scope, and writes idempotent `notifications`, with a UNIQUE key per (event, user, channel). If Valkey is lost, events are not lost.

## 7. Deployment (NFR-01)

`deploy/docker-compose.yml` runs: postgres (with role bootstrap) → one-shot `migrate` (as owner) → `api` (as app role, read-only root FS, non-root UID, no-new-privileges), plus valkey. The Helm chart lands in Phase 4 with the same images and a migration Job (NFR-01 accepts either path).

## 8. ADR-0019 — Stack alignment to v2.0-FINAL (supersedes ADR-0002/0004 in part)

**Decision:** Python 3.12, FastAPI 0.115, SQLAlchemy 2.0 async, asyncpg (Apache-2.0), Alembic with SQL-first migrations, Pydantic 2. Valkey replaces Redis. A PostgreSQL outbox replaces Temporal. **Why:** the spec names FastAPI/Pydantic/SQLAlchemy (§7.1, §8.1) and requires permissive licences (NFR-02). **Consequence:** auth and admin pieces that Django would have provided are built in-house. They are kept small and covered by tests.
