# CSLMS — Specification Revalidation (v2.0-FINAL, 20 Nov 2026)

Source: `cslms_master_functional_and_technical_specification 20112026.md` (the **governing spec**).
Cross-checked against: Phase 0 pack (`docs/phase-0-design/` at the repository root, 4 Nov 2026: ADR-0001…0018, decisions log, data model).

Each finding has a **resolution that is implemented in code**. A resolution marked *(PO)* also needs Product Owner sign-off. It is implemented now as the default and can be changed.

## 1. Precedence rule

The v2.0-FINAL spec supersedes the Phase 0 pack wherever they conflict. Phase 0 decisions that do not conflict are kept: modular monolith, outbox, in-house FSM, three-wall tenant isolation, Valkey over Redis, and no MinIO by default.

| Phase 0 decision | v2.0 spec says | Outcome |
|---|---|---|
| ADR-0002 Django + DRF | FastAPI / NestJS, Pydantic, SQLAlchemy | **Superseded** → Python 3.12 + FastAPI + SQLAlchemy 2 (async) + Alembic + Pydantic v2 (ADR-0019) |
| ADR-0004 Celery + Valkey | Redis queue; Temporal workflow engine | PostgreSQL **outbox** + lightweight worker. Valkey for cache, rate limits and wake-ups. Temporal is **not adopted** (see F-12) |
| ADR-0012 configurable workflow engine | Deterministic FSM with fixed transition matrix (§4) | FSM as **declarative transition table in code**, single `transition()` entry point. Phase 7 (21 Nov 2026) adds per-project rules as a **stricter-only overlay** (staff labels, disable/narrow transitions, require reason/fields; versioned, audited); the base guards cannot be removed and customers keep the fixed stages |
| ADR-0017 per-tenant display keys | `CSLMS-1042` global key | Per-tenant/per-project counters (F-05) *(PO)* |
| ADR-0008 React | Vue 3 or React | React + TypeScript + Vite (portal/workspace split) from Phase 2 |

## 2. Findings

### Consistency defects inside the spec

| ID | Finding | Resolution |
|---|---|---|
| F-01 | §4 diagram and matrix use states **Reopened**, **Duplicate** and **Blocked / Waiting**. The DDL enum has no `reopened` or `duplicate`, and models `blocked` and `waiting_for_reporter` separately. | Enum extended with `reopened` and `duplicate`. `blocked` and `waiting_for_reporter` stay distinct. Both pause SLA. |
| F-02 | §4 matrix grants transitions to **PM**, **Support Lead** and **Lead**, and CCB-05 needs an **Engineering Director**. None of these is in the §3.1 role list. | Added roles `support_manager` (covers PM / Support Lead, TRI-05 escalation target), `engineering_lead` and `engineering_director`. 13 roles seeded in total. |
| F-03 | DDL gives `severity`/`priority` NOT NULL defaults (`low`/`p4`). The Triaged guard requires them to be *populated*, so a default makes "unset" undetectable. TRI-02 says they are set at triage. | Columns are **nullable**. Customers cannot set them (SEC-08). The `→ triaged` guard requires both. |
| F-04 | §4 says "Verified → Released, Closed", but REL-04 closes tickets on the *production deployment webhook*. | Both paths are allowed. Release Manager can transition manually, and the deployment webhook transitions linked items (Phase 4). |
| F-05 | The global key `CSLMS-1042` leaks cross-tenant volume: a customer sees the gap between their own keys. That contradicts the anti-enumeration rules AUTH-03 / REP-06. | Keys come from per-scope counters (`key_counters`). Customer tickets use `{ORG_CODE}-{n}` and internal items use `{PROJECT_KEY}-{n}`. Both match the Git pattern `[A-Z][A-Z0-9]{1,9}-\d+` (DEV-03). *(PO)* |
| F-06 | The §3.2 RLS example only supports one tenant per session. It cannot express staff who work across customers, and `CURRENT_SETTING(...)` without `missing_ok` raises an error instead of failing closed. | GUCs `app.principal_kind`, `app.tenant_id` and `app.staff_scope`, plus SQL helper functions. An unset context matches **no rows**. See `03-database-design.md` §3. |
| F-07 | The spec makes audit logs immutable with `CREATE RULE … DO INSTEAD NOTHING`. That **silently discards** tampering attempts, so they go unnoticed. | A `BEFORE UPDATE OR DELETE` trigger **raises an error**, the app role is `REVOKE`d UPDATE/DELETE, and a SHA-256 hash chain (`prev_hash`, `row_hash`) gives tamper evidence. |
| F-08 | Cross-references that don't resolve: TRI-03 cites `REL-04`, TRI-04 cites `REL-01`, DEV-03 cites `INT-02`, and so on. These IDs are referenced but never defined: `SLA-04`, `NOT-03/04`, `REP-07/08`, `DATA-01..07`, `INT-01..04`, `SEC-04/05/06/09`, `SEC-T04/T09/T11..T15`, `E2E-02..05, 07..09, 11, 12`, `NFR-05/06/08..10/12`, `UX-03`. | The traceability matrix lists only defined IDs. Undefined IDs are tracked as **gaps** in `05-traceability.md` §3 until the spec owner defines them. |
| F-09 | QA-06 says "**resolving** … requires a passing test run". The FSM puts testing *after* Resolved (Resolved → In Verification → Verified). | The test-run gate is applied to **In Verification → Verified**, the only point where it is satisfiable. `→ resolved` requires a linked PR (§4 matrix). |
| F-10 | The transition matrix has no **Rejected** row, yet Closed/Rejected can reopen. The spec also never defines how Reopened returns to work. | `rejected`/`closed → reopened` is allowed within 14 days with a justification (WF-05). `reopened → triaged / assigned / in_progress`. |
| F-19 | (Phase 6) Internal engineering items (epic, story, task, sub-task) started in **New**, and only support roles may move New → Triaged, so engineering backlog work sat in the customer triage queue. | Internal work items are created in **Triaged** ("ready for planning", recorded in the history). Customer-originated items still start in **New** and are triaged by support. The default board's *To do* column includes Triaged. |
| F-21 | (Phase 8.4) GDPR erasure versus the append-only, hash-chained audit log (SEC-07) and the immutable release archives (REL-05). | Erasure **anonymises** the account (all identifiers, sessions, notifications, saved filters, optionally authored comment text) instead of deleting rows; items, time and releases stay as business records under an anonymous author. The audit log is never rewritten (that would destroy tamper evidence); its entries become pseudonymous and are retained under GDPR Art. 17(3)(b)/(e). Automatic deletion of long-closed items is not offered, because release manifests reference them; retention covers sessions, notifications, spent links and optional auto-anonymisation of long-deactivated people. A legal hold on a person or organisation blocks erasure and retention. |
| F-20 | (Phase 6) Setting priority needs `ticket.triage` (support roles), so the engineering lead who owns the backlog could not prioritise it. Team time reports would otherwise be visible to every staff member, since all hold `report.read`. | For **internal** items only (no customer SLA), `dev.manage` may also set severity and priority; customer items remain support-only. New permission `report.time` (support manager, engineering lead, engineering director, auditor) is required to read other people's logged time; everyone may read their own. |

### Stack and licensing corrections (NFR-02: permissive licences)

| ID | Finding | Resolution |
|---|---|---|
| F-11 | **Redis 7+**: Redis ≥ 7.4 is RSALv2/SSPLv1 (and AGPLv3 from 8.0). It is not BSD-3 as the spec states. | **Valkey 8** (BSD-3, protocol-compatible) with the `redis` Python client (MIT). |
| F-12 | **Temporal** is MIT, but it needs its own cluster (frontend, history, matching, worker services) plus Cassandra/PostgreSQL. That is heavy for on-prem RTO < 2 h. The FSM in §4 is deterministic and needs no durable-execution engine. | Not adopted. Durable async work uses a PostgreSQL **transactional outbox** + worker. Revisit only if long-running sagas appear. |
| F-13 | **MinIO**: the Community Edition went to source-only distribution / maintenance mode in late 2025 and is AGPLv3, not "Apache 2.0". | Storage abstraction: **local private volume** by default, any S3-compatible store (SeaweedFS Apache-2.0, Garage, Ceph RGW) optional. Bytes are only ever served through the authorised API (COM-03, SEC-T07). |
| F-14 | The PostgreSQL driver psycopg is LGPL-3.0, which is not in the spec's permissive list. | **asyncpg** (Apache-2.0). |
| F-15 | Keycloak as the *only* IdP adds a JVM service to the minimum install. | Native OIDC-compatible module: Argon2id passwords, JWT access + rotating refresh tokens, TOTP MFA. Keycloak stays an **optional** external IdP (Phase 2, PORT-01). |

### Non-functional baselines to confirm *(PO)*

| ID | Item | Spec value | Note |
|---|---|---|---|
| F-16 | RPO | < 15 min | Requires continuous WAL archiving (pgBackRest, MIT) from day one. Phase 0 had assumed 24 h. The spec value is adopted. |
| F-17 | Load | 500 staff + 5,000 portal concurrent | 10× the Phase 0 sizing. Pool sizing and load tests in Phase 4 target this. |
| F-18 | Semantic duplicates (TRI-03) "vector similarity" | — | Phase 2 ships `pg_trgm` + full-text similarity, which is deterministic and needs no model. `pgvector` (PostgreSQL licence) embeddings are optional and need a self-hosted embedding model. |

## 3. Phase 0 decisions still open (carried forward)

D-001 operating model and D-026 MVP boundary need the sponsor. The defaults used now are multi-tenant SaaS-style deployment, packaged for self-host, with MVP = §10 Phases 1–4. D-003 and D-005 are now settled: no LGPL driver (F-14), and RLS is mandated by the spec (§3.2).
