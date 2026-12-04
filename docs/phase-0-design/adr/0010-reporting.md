# ADR-0010 Reporting and query builder
**Status:** Proposed
## Decision
* **Field registry**: a declarative catalogue of queryable fields (core + custom) per entity with type, allowed operators, visibility class, masking rule, sortable/groupable flags and index hint.
* **Query AST** (JSON, versioned): `{entity, filter: {and|or: [...] | {field, op, value}}, columns, sort, group_by, aggregates, relative-date tokens}`. Validated against the registry for the *requesting principal*. An invisible field is "unknown field", indistinguishable from a typo.
* **Compiler** → Django ORM `Q`/annotations only. No user-supplied SQL. Applies `scope_queryset()` **before** grouping and aggregation.
* **Execution guards**: `statement_timeout` per query class (interactive 5 s, export 10 min), max rows interactive (10k) and export (configurable), max groups.
* **Reporting DB**: P7 starts with a `reporting` schema of views and materialised views on the primary, refreshed by jobs. A streaming replica comes when load requires. Views include `tenant_id`/visibility so RLS policies apply to reporting roles too.
* **Customer aggregates** are computed only over the customer's own tenant. Customer principals cannot select dimensions that span other tenants. A small-count threshold (k, default 5, D-022) suppresses masked cells for internal audiences whose field visibility is restricted.
* **Saved queries/reports/dashboards** store definitions plus sharing scope (private/role/team/org). The viewer's permissions apply on every run (RPT-03).
* **Scheduled reports** run once *per recipient as that recipient*. Recipients must currently hold the permission at send time. Content is attached only if the policy allows, otherwise a link is sent. Every delivery is audited (AT-15).
* **Exports**: async job, file in private store with TTL, downloadable only by requester, audited, CSV-injection neutralised (`= + - @` prefixed).
* **Optional BI**: Apache Superset (Apache-2.0) connects as `cslms_bi` to the reporting schema only. RLS policies key on a per-BI-user mapping, or BI is restricted to internal global-scope analysts (D-014). No production-table access.
* **Metric definitions** live in `reporting-metrics.md` and the registry. Each one is versioned and product-owner approved.
