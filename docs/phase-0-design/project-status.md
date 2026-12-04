# CSLMS — Project Status

_Last updated: 4 Nov 2026_

| Item | Status |
|---|---|
| Current phase | **P0 Discovery & design: deliverables drafted, awaiting approval** |
| Code | None written (by design) |
| Tests | None exist yet. Nothing executed. |
| Verified in this phase | Package licences and latest versions read from PyPI and npm registries (4 Nov 2026). Valkey, Redis, MinIO and Forgejo licence status confirmed from web sources. Django support windows from endoflife.date. |
| Not verified | Upstream LICENSE files of infrastructure components (marked KNOWN). Transitive dependency licences (Phase 1 SBOM). Compatibility matrix (DRF ↔ Django 6.1, allauth ↔ Django 6.1, Python 3.14 readiness). |
| Blocking decisions open | D-001, D-003, D-005, D-026 |
| Next step | On approval: Phase 1 (foundation) per `phase-plan.md` |

## Resume checklist for a new session
1. Read `docs/project-status.md`, `docs/decisions-log.md`, `docs/phase-plan.md`.
2. Check which D-xxx entries are approved. Never re-ask answered ones.
3. Continue the current phase's task list. Update this file at the end of each work session.
