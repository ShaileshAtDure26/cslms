# CSLMS — Database Design

Physical DDL: `backend/migrations/sql/0001_schema.sql` (all modules) and `0002_security.sql` (RLS + privileges). It is applied by Alembic as the owner role. The schema for **every functional module is created now**, so later phases add services and APIs, not tables. Each phase may still add columns through normal migrations.

## 1. Roles

| DB role | Use | Privileges |
|---|---|---|
| `postgres` (superuser) | First boot only: creates roles, DB and extensions | — |
| `cslms_owner` | Migrations, bootstrap | Owns all objects. Not superuser. |
| `cslms_app` | Runtime API and worker | DML only. `NOBYPASSRLS`. No UPDATE/DELETE on `audit_logs`, `ccb_votes`, `deployments`. No UPDATE/DELETE on `ticket_transitions`. Read-only on the RBAC catalog. |

## 2. Tables by module

| Module | Tables | Tenant-scoped (RLS by org) | Notes |
|---|---|---|---|
| Core / identity | `organizations`, `users`, `roles`, `permissions`, `role_permissions`, `user_roles`, `refresh_tokens` | orgs, users | One `internal` org (partial unique index). `short_code` is immutable. `user_roles` has scope global/org/project and validity window. |
| Catalog | `products`, `projects`, `project_customers`, `components`, `environments`, `key_counters` | project_customers, key_counters | Projects belong to the internal org. Customers see a project only through a subscription. Components have a customer-visible flag. |
| Work items (M1/2/5) | `tickets`, `ticket_comments`, `ticket_attachments`, `ticket_links`, `ticket_watchers`, `ticket_transitions` | all except links | `tickets` = spec table + hierarchy, resolution, SLA and lifecycle columns. Generated `search_vector` (GIN) and trigram index on title (TRI-03). `version` drives optimistic locking. |
| Requirements (M3) | `requirement_specs`, `effort_estimates` | staff-only | Risk inputs: schema change, API break, security impact, new deps (REQ-04). |
| CCB (M4) | `ccb_reviews`, `ccb_votes`, `freeze_windows` | staff-only | Votes are immutable. Non-approve votes need a comment (CHECK). One open review per ticket. GiST index on freeze range. |
| Agile / SCM (M5) | `sprints`, `boards`, `scm_repositories`, `scm_links`, `inbound_webhook_deliveries` | staff-only | Board columns map to FSM states. Webhook deliveries are unique by `(source, delivery_id)` for idempotency. |
| QA (M6a) | `test_suites`, `test_cases`, `test_case_links`, `builds`, `test_runs`, `test_results` | staff-only | `automation_ref` is unique per project, used for JUnit/Cucumber ingest (QA-04). Results link the verified ticket (QA-06 gate) and the auto-created defect (QA-05). |
| Releases (M6b) | `releases`, `release_items`, `deployments` | staff-only | `deployments` is immutable. It stores the SHA, image digest, test run IDs and the frozen manifest with its SHA-256 (REL-05). |
| SLA | `business_calendars`, `calendar_holidays`, `sla_policies`, `sla_clocks`, `sla_pauses`, `sla_escalations` | sla_clocks | One policy per tier × priority (× component). `sla_escalations` PK `(clock, threshold)` gives repeat-safe escalation (SLA-03). |
| Notifications | `outbox_events`, `notifications`, `webhook_subscriptions` | notifications per user | Outbox: any principal may insert, only the system reads. |
| Reporting | `saved_searches` | yes + owner/shared | REP-03 |
| Platform | `system_settings`, `audit_logs` | audit readable by staff in scope | Hash chain + append-only (F-07). |

## 3. RLS context contract

```
app.principal_kind  customer | staff | system      (unset ⇒ 'none' ⇒ no rows)
app.tenant_id       customer org UUID
app.staff_scope     '*' | 'uuid,uuid,…'            (orgs from org grants + customers of granted projects + internal org)
app.user_id         acting user
```

Helper functions live in schema `cslms_sec`: `principal_kind()`, `is_staff()`, `current_tenant()`, `can_see_org(uuid)`.

Rule of thumb: write policies are split from SELECT policies wherever a `FOR ALL` policy would widen read visibility. When a principal may write a row it may not read back (customer transition history, invite grants), the app inserts **without `RETURNING`**.

## 4. Integrity rules enforced in the database

* `organization_id` is immutable on users and tickets. `short_code` and `kind` are immutable on organizations.
* Children cannot disagree with their parent ticket's tenant (composite FKs).
* A duplicate's canonical ticket must be in the same tenant. A parent must be in the same tenant or internal.
* `status = 'duplicate'` ⇒ `canonical_ticket_id` is set. A ticket can't be its own parent or canonical.
* CCB non-approve votes require a comment.
* Audit, votes and deployments are append-only, with a trigger that raises and privileges revoked.
* Display keys are unique. Prefixes (org short codes and project keys) share one namespace, checked by the API, with the unique key as backstop.

## 5. Indexing and performance (NFR-07, REP-06)

* Tenant-leading composite indexes: `(organization_id, status)` and `(organization_id, created_at DESC)`, so keyset pagination stays index-only.
* GIN on `search_vector` (FTS) and on `title gin_trgm_ops` (duplicate suggestion).
* Partial indexes on open-SLA due dates, active outbox and running clocks.
* `statement_timeout = 5s` is set on the app connection (REP-06). Page size is ≤ 100.
* Monthly partitioning of `audit_logs` is deferred to Phase 4. The chain is per table and stays valid when partitioned by seq range.

## 6. Backup and recovery (NFR-04)

Target RPO < 15 min uses continuous WAL archiving with pgBackRest (MIT), deployed in Phase 4. Each backup set also exports the latest audit `row_hash` as a tamper anchor.
