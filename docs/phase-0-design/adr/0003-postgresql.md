# ADR-0003 PostgreSQL
**Status:** Proposed
## Decision
PostgreSQL 18 (PostgreSQL License) as the single system of record. Extensions: `pg_trgm` and `btree_gin` (both contrib, same license). No proprietary extensions. Driver: psycopg 3 (LGPL-3.0-only; used unmodified as a dynamically loaded library, see D-003).
Usage: relational integrity, RLS (ADR-0005), FTS (ADR-0009), materialised views / reporting schema (ADR-0010), advisory locks and sequences for ID allocation (ADR-0017), outbox and job state (ADR-0004).
## Consequences
+ One stateful system to back up and secure.
− PostgreSQL major-version upgrades follow a documented `pg_upgrade` runbook.
## Open
Exact major version (17 vs 18) is confirmed at Phase 1 against Django's support matrix (D-017).
