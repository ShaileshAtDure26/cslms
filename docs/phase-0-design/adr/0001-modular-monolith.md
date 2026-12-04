# ADR-0001 Modular monolith
**Status:** Proposed
## Context
Scope covers ~16 functional areas that share one transactional core: work items, workflow, approvals, audit and outbox. Master Prompt §14 asks for a monolith unless a requirement justifies microservices. No requirement does: there is no independent scaling need, no separate team ownership, no polyglot need.
## Decision
One Django project, one container image, run as three process types (web, worker, scheduler). Modules are Django apps arranged in the layers of `architecture.md` §3. Boundaries are enforced with `import-linter` contracts. Cross-module calls go through `services.py` APIs and domain events. No module writes to another module's tables.
## Consequences
+ Single-transaction consistency for approval + audit + outbox. Simple ops on-prem.
+ Modules can later be extracted along event boundaries if ever needed.
− Discipline is needed to keep boundaries. CI contracts make violations fail the build.
## Alternatives
Microservices (rejected: operational burden, distributed transactions). Unstructured monolith (rejected: maintainability).
