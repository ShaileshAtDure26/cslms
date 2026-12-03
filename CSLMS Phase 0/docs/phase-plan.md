# CSLMS — Implementation Roadmap

Phases follow the Master Prompt's gates. Each phase ends with: a summary of what was built, files changed, commands run with **actual** results (pass/fail/skip/not-run), updated traceability, ADR, licence and risk registers, then a request for approval.

## Mapping to scope §12.1

| Scope phase (§12.1) | Master Prompt phase(s) | Reason for re-ordering |
|---|---|---|
| 0 Discovery & design | P0 | – |
| 1 Platform foundation | P1 + P2 | Isolation tests before business modules |
| 2 Customer portal & support | P3 + P5 | Workflow engine (P4) must exist before SLA pause-by-status and triage transitions |
| 3 Requirements & change control | P4 (engine, approvals) + P6 (backlog UI) | |
| 4 Engineering, QA & releases | P6 | |
| 5 Reporting & integrations | P7 (+ webhooks in P6) | Basic customer/support dashboards ship earlier (P3/P5) |
| 6 Hardening & rollout | P8 | Hardening also runs continuously (security tests from P2) |
| – | P9 (R2) | Deferred *Should/Could* items, still in the matrix |

## Phases

| Phase | Scope (key requirement IDs) | Exit criteria | Indicative duration* |
|---|---|---|---|
| **P0 Discovery** (this) | Requirements inventory, ADRs, threat model, licence register, data model, risks, decisions | Architecture and blocking decisions approved | done when approved |
| **P1 Foundation** | Repo layout, backend and two frontend shells, Compose stack (proxy, web, worker, scheduler, db, valkey, mailpit), env examples, lockfiles, ruff/mypy/eslint, import-linter contracts, CI (tests, licence gate, SBOM, pip-audit, npm audit, gitleaks, migration check, offline-build check), health/ready/metrics, structlog + correlation IDs, problem+json, audit infra, outbox skeleton, i18n scaffold, UI shell with a11y baseline. **IDs:** NFR-SEC-07/09, NFR-AVL-01, NFR-MNT-01, MP-01/02/03/07/08/13, LIC-05, AT-14, FR-AUD-01/02 (infra) | A new developer runs `make up` and `make test` from the README. Checks pass. No secrets committed. SBOM produced. | 2–3 wks |
| **P2 Identity & authorization** | Users, orgs, contacts, products/projects/teams/queues, roles, scoped assignments, access grants, allauth local + MFA + OIDC, sessions/tokens, `access_policy`, RLS policies, admin screens, effective-access explain. **IDs:** FR-IAM-01..06 (SAML in P6), ROLE-01, AZ-01..15, API-01/03/04, NFR-SEC-03/04, AT-13 | Positive and negative permission tests pass for API and UI. Cross-tenant access denied on a synthetic resource and on all P2 endpoints (AT-01 pattern). RLS tests pass as `cslms_app`. | 3–4 wks |
| **P3 Work items & portal** | Types, field definitions, forms, display IDs, items, comments/internal notes, attachments (+scan), links, watchers, revisions, history, soft delete, customer list/detail/create, customer projections, basic notifications (submit, public comment), basic customer dashboard, basic CSV of own list. **IDs:** FR-PORT-01..06, 09 (lists), FR-WI-01..05, 08, 09, FR-SUP-08, FR-COM-01/02 (basic), NTF-01/06, BR-01..03/06/07, DM-04/05, MP-04/14, AT-02/03/04 | Full create/read/update works. Internal content never reaches customers (API, UI, email). ISO suite green for every P3 endpoint. | 4–5 wks |
| **P4 Workflow, approvals, change control** | Engine + versions + guards/actions registry, status-label mapping, seeded workflows (request, defect, change, requirement statuses), approval policies (sequential/parallel/N-of), revision-bound decisions, SoD, delegation, impact assessment, emergency path, re-approval on material change, customer approver step, portal actions (draft/cancel/reopen/withdraw/approve). **IDs:** FR-CHG-01..08, FR-PORT-07/08, FR-REQ-05 (revisions)/07, FR-ADM-01/02 (workflow, approvals), WF-01..09, BR-04/05, DM-07, NTF-04, MP-10, AT-05/06 | Workflow and authz tests pass, including prohibited transitions via API, bulk and import paths. | 4–5 wks |
| **P5 Support, SLA, notifications** | Queues, routing, triage board, bulk ops with preview, duplicate suggestions, calendars/holidays, SLA policies, clocks, pause/resume, warnings/breach escalation, canned replies, full notification events, preferences, retries, dedupe, digests, automation rules, support dashboard basic, ops page. **IDs:** FR-SUP-01..07, FR-WI-06 (detect)/07, FR-COM-01..04, FR-ADM-02 (SLA/routing), WF-10, NTF-02/03/05/07, INT-01 (outbound), BR-08, AT-07 | Deterministic tests for time calculations, holidays, DST/timezone boundaries and duplicate-event prevention. | 3–4 wks |
| **P6 Requirements, dev, QA, releases, KB, integrations** | Requirement detail, scoring, backlog ranking, milestones, traceability view, tasks from approved sources, boards/iterations, review checklist, SCM/CI inbound webhooks + adapters, outbound webhooks, test cases/revisions/suites/runs/results/evidence, defect from failure, release records, readiness checklist, gates and waivers, deployments, customer-safe release notes, KB + targeting + portal suggestions, SAML. **IDs:** FR-REQ-01..04, FR-DEV-01/02/04/05, FR-QA-01..06, FR-REL-01..06, FR-KB-01..03, FR-PORT-10, INT-02/03/07, API-05, AT-08/09 | End-to-end traceability demonstrated: customer request → approval → task → test evidence → release → closure. | 5–6 wks |
| **P7 Query builder & reporting** | Field registry, AST compiler, saved/shared queries, column selection, relative dates, dashboards (all 9), metric definitions, drill-down, async exports CSV/JSON, scheduled reports per recipient, reporting schema/views, optional Superset role, access-review reports. **IDs:** SRCH-01..06, DSH-01..09, RPT-01/03..07, FR-DAT-01, FR-PORT-09 (export), FR-IAM-06 (report), INT-05/06, PRV-02, NFR-PERF-03, AT-10/15 | Cross-tenant negative tests pass for every report, query and export path. Large exports do not block interactive requests (measured). | 4–5 wks |
| **P8 Hardening & production readiness** | Threat-model review, dependency/licence audit, SBOM per release, performance tests at D-015 targets, accessibility audit, backup/restore drill, upgrade rehearsal (incl. Django 6.2 LTS), config export/import, data import, retention/legal hold/anonymisation, data-quality jobs, maintenance/read-only mode, runbooks, UAT. **IDs:** FR-ADM-04/06, FR-DAT-02..04, NFR-PERF-01/02, NFR-BCP-01, NFR-SEC-02/05/08/10, NFR-ACC-01, PRV-01/04/05/06, ENV-03/04, AT-11/12 | No unresolved critical/high security defects without approved mitigation. Restore and deployment verified. Known limitations documented. | 3–4 wks |
| **P9 R2 increment** | FR-WI-06 (merge), FR-REQ-06, FR-DEV-03/06, FR-ADM-05, INT-01 inbound, INT-04, RPT-02 PDF, attachment text search | Per-item acceptance criteria | 3–4 wks |

\*Indicative for 1–2 developers with AI assistance (D-033). Total P1–P8 ≈ 28–36 weeks, in line with the scope's own 22–34 week range plus the extra hardening gates. Not a commitment.

## MVP definition

MVP = P1–P8 = every *Must* + the *Should* items marked `MVP` in `requirements-traceability.md`. A **pilot** with friendly customers is possible after P5 + a P8 security slice (isolation review, backup/restore), if you want earlier feedback. Recommended, because adoption risk R-08 is real.

## Cross-phase quality gates (every phase)

* Tenant-isolation suite: every new endpoint/channel adds negative tests. A CI check fails if a DRF view has no `policy` declaration or no ISO test tag.
* Licence gate + SBOM regenerate on dependency change.
* Migrations reversible or explicitly marked one-way, with a documented contract step.
* a11y checks on new screens. i18n keys only.
* Documentation updates: traceability, decisions, risks, status, CHANGELOG.

## Phase 1 detailed task list (to start on approval)

1. Repo skeleton: `backend/`, `frontend/{portal,workspace,shared}`, `deploy/compose`, `deploy/systemd`, `docs/`, `scripts/`.
2. Backend project with the 19 module packages (empty apps), settings split by env var, `platform_core` (UUIDv7 base model, request context, problem+json handler, correlation-ID middleware, outbox model, audit model + triggers + roles migration).
3. DB roles bootstrap (`cslms_owner`, `cslms_app`, `cslms_reporting`) and a migration runner using owner credentials.
4. Celery app, queues, beat with DB schedules, idempotent sample task + test.
5. Health/ready/metrics endpoints + tests.
6. Frontend: Vite workspace, two entry points, shared UI kit (react-aria), routing shells, i18n, API client generation from OpenAPI, Playwright + axe smoke test.
7. Compose: proxy (Nginx with security headers, X-Accel internal location), web, worker, scheduler, db, valkey, mailpit. Non-root images.
8. CI pipeline definition (provider-neutral scripts invoked by Forgejo Actions, Woodpecker or Jenkins; no proprietary CI required): lint, type-check, unit/integration tests against PostgreSQL service, licence gate, SBOM, audits, secret scan, offline-build check.
9. Docs: README quick start, `.env.example`, `docs/sbom-process.md`, `docs/test-strategy.md`, `THIRD_PARTY_NOTICES.md` generator, `CHANGELOG.md`.
