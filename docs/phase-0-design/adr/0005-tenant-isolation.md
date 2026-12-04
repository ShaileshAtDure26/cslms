# ADR-0005 Tenant isolation
**Status:** Proposed. **Security-critical.**
## Context
One deployment serves many customer organisations (§2.3). Customers must never learn of other tenants' records via any channel. Internal staff need scoped cross-tenant access.
## Decision: defence in depth, three walls
**Wall 1: Data model**
* `organization` is the tenant. Every tenant-owned table carries `tenant_id uuid NOT NULL` (FK). Internal-only records (tasks, test cases, releases, risks) carry `tenant_id NULL` with `ownership = INTERNAL`, and a check constraint ties the two together.
* `tenant_id` is set by the service layer from the authenticated principal (customers) or from the explicitly chosen and authorised org (staff). A trigger forbids UPDATE of `tenant_id` (D-009 covers the audited re-home path).
* Child rows (comments, attachments, links, approvals, SLA clocks) carry a denormalised `tenant_id`. A composite FK `(parent_id, tenant_id)` → parent `(id, tenant_id)` makes a mismatch impossible at the DB level.
* Links between items of different tenants are allowed only between an internal item and a tenant item, or between items of the same tenant. A trigger enforces this (D-010).

**Wall 2: Central policy layer (`access_policy`)**
* The `Principal` is resolved from the session or token. It holds the user, principal kind (customer/staff/service), the effective permission set and the set of scope grants (org, product, project, queue, team, global), with expiry.
* `scope_queryset(principal, action, qs)` is the only way list, count, search, report, export, autocomplete, notification-recipient and background code obtains rows. Model managers default to an `Unscoped` sentinel that raises if evaluated outside `access_policy` (fail closed). An architecture test enforces this.
* `authorize(principal, action, obj)` for object operations. Denials of both kinds (missing, or forbidden) return the same 404, constant-shape body, and a similar code path to limit timing differences.
* Field projection: each field (core and custom) has a visibility class `PUBLIC | INTERNAL | RESTRICTED(permission)`. Serializers are generated per audience: `CustomerProjection` and `StaffProjection`. Customer projections are allow-lists, never deny-lists.

**Wall 3: PostgreSQL Row-Level Security** (recommended, D-005)
* The app connects as role `cslms_app` (no BYPASSRLS, not owner). Migrations run as `cslms_owner`.
* Per transaction the app sets `SET LOCAL cslms.principal_kind`, `cslms.tenant_ids` (uuid array or `*` for global-scope staff) and `cslms.internal` (bool).
* Policy on tenant-owned tables: customers see `tenant_id = ANY(tenant_ids)` only, and never `ownership = INTERNAL` rows. Staff see `tenant_id = ANY(tenant_ids) OR tenant_id IS NULL` (finer project/queue scope stays in Wall 2). An unset setting matches nothing (fail closed).
* Visibility-classified child tables (comments, attachments) add `visibility = 'PUBLIC'` for customer principals.
* Background jobs set the same GUCs for the principal they act on behalf of. Jobs with no principal context run as a `system` kind that is permitted only on explicitly whitelisted tables.
* Reporting/BI roles get their own RLS policies on reporting views (ADR-0010).

**Channel coverage checklist** (each gets negative tests): REST endpoints, bulk endpoints, search, autocomplete, counts/badges, dashboards, query builder, exports, scheduled reports, notifications (recipient resolution + content), webhooks (subscription scope + payload), attachments (metadata + bytes), link previews, audit views, release notes, KB, calendar feed, import (cannot write into another tenant), error messages, ID formats (ADR-0017).
## Consequences
+ A single bug in Wall 2 does not become a cross-tenant breach for customer principals.
− RLS adds per-transaction `SET LOCAL`. Requires `ATOMIC_REQUESTS`-style transactions on read paths and PgBouncer only in transaction mode (or no pooler). Small performance cost, to be measured in P8.
− RLS policies need migration-managed tests (pgTAP-style SQL tests, or Python tests run against the DB as `cslms_app`).
## Alternatives
App-only enforcement (weaker). Schema-per-tenant (django-tenants, MIT; it complicates cross-tenant staff views). DB-per-tenant (strongest; can be offered as *separate deployment* per customer, D-004).
