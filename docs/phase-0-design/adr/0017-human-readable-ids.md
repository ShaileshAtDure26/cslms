# ADR-0017 Human-readable identifiers
**Status:** Proposed (D-007). **Security-relevant.**
## Context
The scope example `REQ-2026-00123` implies a global per-type yearly sequence. A customer who submits two requests a week apart and sees `00123` then `00150` learns that 26 other requests were created. That leaks other tenants' volume (Master Prompt: no existence leaks via IDs).
## Decision
* Internal primary key: UUIDv7 (time-ordered, good index locality). Exposed in API URLs alongside the display key. Never sequential.
* Display key for **tenant-owned** records: `{ORGCODE}-{TYPE}-{seq}`, e.g. `ACME-CR-00042`, where `seq` is a **per-tenant, per-type** counter allocated in-transaction (row-locked counter table, gap-tolerant). Year segment optional via config (`ACME-CR-2026-0042`).
* Display key for **internal** records: `{TYPE}-{seq}` (e.g. `TASK-01234`). These are never shown to customers.
* Keys are unique (unique constraint) and immutable. A lookup by display key goes through `scope_queryset` like any other.
## Consequences
+ No cross-tenant volume leak. Staff still see a unique, meaningful key.
− Differs from the scope example format. Needs product-owner approval.
