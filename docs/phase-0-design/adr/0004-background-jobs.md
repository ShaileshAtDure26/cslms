# ADR-0004 Background jobs: Celery + Valkey + transactional outbox
**Status:** Proposed
## Context
Need notifications, SLA timers and escalations, scheduled reports, large exports, webhook delivery, imports and retention jobs. Requirements: durable, idempotent and retry-safe (MP-07, FR-COM-04). The Master Prompt directs us to confirm the broker license.
## Decision
* Celery 5.6 (BSD-3-Clause) with **Valkey 9** (BSD-3-Clause, Linux Foundation project) as broker. Python client: `redis` 8.x (MIT). Valkey speaks the protocol. The `valkey` client (MIT) is an alternative.
* **Do not use Redis server ≥ 7.4.** Redis 7.4 moved to RSALv2/SSPLv1. Redis 8 added AGPLv3 as a tri-license option. AGPL is OSI-approved, but Valkey avoids the obligation analysis entirely.
* **PostgreSQL is the durable source of truth:** every async effect starts as an `outbox_event` row in the business transaction. Valkey carries only transient messages. A sweeper re-dispatches undelivered outbox rows. Celery result backend: none, or django-celery-results (BSD).
* Idempotency: `job_execution(outbox_id, handler)` unique. Handlers re-check state before acting.
* Scheduling: django-celery-beat (BSD) with DB-stored schedules, so the scheduler process is stateless.
* Queues are separated so a flood of exports cannot starve SLA timers.
## Consequences
+ Broker loss cannot lose a notification or SLA escalation.
− Two runtime stateful components (PostgreSQL, Valkey). Valkey data is disposable.
## Alternatives
Procrastinate (MIT): PostgreSQL-only queue with transactional enqueue, one component fewer. Less mature ecosystem. Kept as fallback (D-006). Dramatiq (LGPL-3.0): no advantage here.
