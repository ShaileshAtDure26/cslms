# CSLMS — Project Status

_Last updated: 20 Nov 2026_

| Item | Status |
|---|---|
| Current phase | **1.0.0-rc1 + Phases 5, 6 and 8 (enterprise readiness: SSO OIDC/SAML, SCIM, GDPR, Slack/Teams, import, scale & assurance).** Positioning: specialised platform for regulated customers. Phase 9 (service desk + AI) and Phase 7 (custom fields, project workflow rules that can only tighten the fixed lifecycle) delivered 21 Nov 2026. Go-live checklist: `07-release-readiness.md`; security pack: `08-security-pack.md` |
| Tests | **Backend 132 passed, 0 failed** (PostgreSQL 16, RLS-bound app role). **Frontend:** type-check clean, 16 unit tests pass (incl. Markdown safety), build OK. Lint clean. pip-audit and npm audit: 0 vulnerabilities. |
| Deployment check | Clean Compose deploy; full Phase 4 scenario through nginx; signed-in screenshots; OWASP ZAP baseline 0 failures; load test 300 VUs, all p95 targets met; backup and restore into a clean stack (RTO 13–21 s, audit chain intact); WAL archiving verified; Helm chart linted and rendered. |
| Phase 5 check | Migration 0008 applied to the running stack. End-to-end through nginx and Mailpit: onboard, invitation e-mail, accept, customer admin invites a colleague; wrong domain → 422, staff role → 403, single-use token. Screenshots of every admin tab, portal My organization, and dark mode. |
| Phase 6 check | Migration 0009 applied to the running stack. Demo epic CORE-8 with stories, sprint planning, time and a mention created through the API; click-through of Backlog (rank, sprints), epic roll-up, story (parent, labels, watch, rendered mention), + New dialog, Search label filter and bulk bar, Time page; dark mode; no browser errors. |
| Not yet verified | Spec-scale load (5,500 users); clean Ubuntu 22.04 host; Helm on a real cluster; off-host WAL; external penetration test. |
| Decisions needing Product Owner sign-off | F-05 ticket key format · F-02 added roles · F-16 RPO 15 min tooling · F-17 load target · F-08 undefined requirement IDs · Phase 0 D-001 operating model |

## Resume checklist for the next session

1. Read `01-spec-revalidation.md`, `04-phase-plan.md` and this file.
2. Run `docker start cslms-test-pg`, then `pytest -q` in `backend/`. It must be green before you change anything.
3. Next work: the open items in `07-release-readiness.md` §6, then the deferred features in `04-phase-plan.md`.
