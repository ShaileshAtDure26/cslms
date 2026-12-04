# CSLMS — Phased Delivery Plan

The platform foundation is built once: architecture, full database design, tenant isolation, RBAC, workflow engine and audit. Functional modules then ship in phases on top of it. Phases follow spec §10. Every phase must exit with the cross-phase gates green.

## Cross-phase gates (every phase, every PR)

1. The isolation suite passes: every new endpoint adds a cross-tenant 404 test and a customer-projection test.
2. New status changes go through `workflow.transition()` only. Any new guard gets a negative test.
3. Lint passes, the test suite passes, and the migrations apply on a clean database.
4. Docs are updated: traceability matrix, revalidation findings and decisions.

## Phase 1 — Core Foundation & Tenant Isolation ✅ (this delivery)

| Deliverable | Status |
|---|---|
| Full DDL for all 7 modules + RLS + privileges + triggers | Done |
| RBAC catalog (13 roles, 32 permissions), scope-aware default-deny | Done |
| Auth: login/lockout, JWT + rotating refresh, reuse detection, TOTP MFA | Done |
| Core CRUD: organizations, users, role grants, projects, components | Done |
| Tickets: create/read/update/search/facets, comments vs internal notes, per-tenant keys | Done |
| FSM (§4 matrix) with all cross-module guards | Done |
| Audit trail (append-only, hash chain, verify API/CLI); outbox | Done |
| Health endpoints, problem+json, correlation IDs | Done |
| Docker Compose stack (db, valkey, migrate, api) | Done |
| Helm chart | Moved to Phase 4 (NFR-01 is satisfied by Compose) |

## Phase 2 — Customer Portal & Support Desk ✅ (delivered 20 Nov 2026)

| Deliverable | Status |
|---|---|
| SLA engine: business calendars, holidays, DST, pause/resume, priority re-targeting, reopen continuation | Done |
| SLA escalations at 50 % (unassigned first response, TRI-05), 75 % and 100 %, repeat-safe | Done |
| Outbox worker: recipient-scoped in-app and e-mail notifications, signed webhooks with SSRF guard and retries | Done |
| Attachments: API-only upload/download, magic-byte allow-list, random keys, optional ClamAV, audience control | Done |
| Triage queue (TRI-01) with suggested priority (TRI-02); duplicate and similar-request suggestions (TRI-03) | Done |
| Customer reply auto-resumes "Waiting for Reporter" (E2E-10) | Done |
| Browser sessions: HttpOnly SameSite=Strict refresh cookie; access token in memory only | Done |
| Customer portal SPA and staff workspace SPA (separate bundles), nginx with strict CSP | Done |
| `seed-demo` CLI; Compose adds worker, web and optional Mailpit | Done |
| Deferred | External OIDC federation (Keycloak/customer IdP), Markdown rendering (text is shown as escaped plain text), browser E2E automation, attachment storage on S3 |

## Phase 3 — Architectural Governance & Development Integration ✅ (delivered 20 Nov 2026)

| Deliverable | Status |
|---|---|
| Requirements workspace: spec, affected services, rollback plan, deployment window, effort matrix (dev/QA/devops/docs) | Done |
| Risk score (REQ-04): schema +25, breaking API +35, security 0/10/20/35, deps +5 each (max 20); > 50 or breaking ⇒ CCB | Done |
| Auto-routing to CCB on completed analysis (REQ-05); analysis locked while under review | Done |
| Dependency graph (REQ-03) over links + hierarchy; DB trigger forbids linking two different customers | Done |
| CCB: auto-opened reviews, vote engine (majority/unanimous, conditional), mandatory comments, immutable votes | Done |
| Freeze windows block the decisive approval (CCB-03); emergency dual sign-off by System Admin + Engineering Director (CCB-05) | Done |
| CCB notifications: approvers on open; customer managers on approval (CCB-06) | Done |
| Hierarchy Epic → Story → Task → Sub-task with cycle protection (DEV-02) | Done |
| Sprints, boards mapped strictly to FSM states, drag-and-drop through guarded transitions (DEV-01) | Done |
| Burn-down, velocity, epic progress (DEV-06) | Done |
| Signed GitHub/GitLab/Gitea webhooks: idempotent, project-scoped key linking; branch ⇒ in progress (DEV-04); merged PR + green CI ⇒ resolved (DEV-05) | Done |
| Deferred | Outbound PR status checks, re-approval on material change after a decision (analysis is locked during review instead), board WIP limits |

## Phase 4 — QA, Release Management & Operational Launch ✅ (delivered 20 Nov 2026)

| Deliverable | Status |
|---|---|
| Test repository: suites, cases (steps, data, expected), versioned on content change (QA-01) | Done |
| Bi-directional case ↔ item links (QA-02); manual runs with evidence (QA-03) | Done |
| JUnit XML / Cucumber JSON ingest via CI service-account tokens, XXE-safe (QA-04) | Done |
| Auto-defect on failure inheriting component, environment and build, linked to the item (QA-05) | Done |
| Verification gate counts linked automated evidence; separation of duties (QA-06/07) | Done |
| Regression run compiled from release scope + regression suites (QA-08) | Done |
| Releases: manifest, readiness auditor with itemised blockers, approval freezing evidence (REL-01/02) | Done |
| Tenant-filtered customer release notes + internal notes (REL-03) | Done |
| Production deployment releases scope through the workflow, notifies customers (REL-04) | Done |
| Immutable deployment archive with SHA-256 manifest and integrity check (REL-05) | Done |
| Dashboards: MTTR, SLA breach rate, reopen count, created vs resolved, workload; customer view (REP-02) | Done |
| Saved searches personal/shared within tenant (REP-03); CSV/XLSX export with formula neutralisation (REP-04/05) | Done |
| Service accounts + PATs (hashed, expiring, revocable); login/refresh/webhook rate limiting | Done |
| Helm chart (lint + render verified); WAL archiving; backup/restore scripts with audit anchor | Done |
| Dependency audit (pip-audit, npm audit) — all findings remediated; licence inventory | Done |
| OWASP ZAP baseline, load test, backup/restore drill | See `07-release-readiness.md` |

## Phase 5 — Administration & Customer Self-Service ✅ (delivered 20 Nov 2026)

Added after RC1 review: the admin capabilities existed only as APIs, so this phase adds the console and delegation.

| Deliverable | Status |
|---|---|
| Workspace **Admin console** (`/workspace/admin`), tabs shown per permission: Overview, Customers, Users & access, Master data, Integrations, Settings, Audit log (Auditor role only, SEC-07) | Done |
| Customer onboarding wizard: org + tier + product subscriptions + MFA/domain policy + invited customer admin, in one atomic step | Done |
| Customer detail: tier, (de)activation, MFA policy, allowed e-mail domains, subscriptions, users | Done |
| User directory and detail: grant/revoke roles, suspend/reactivate/deactivate, resend invitation, send password reset, reset MFA, unlock | Done |
| Master data: products, projects (components, environments), SLA policies, business calendars and holidays | Done |
| Integrations: CI service accounts and tokens (shown once), outbound webhooks with signing secret | Done |
| System settings: security policy (password length, lockout, link validity, staff MFA), branding, mail sender | Done |
| E-mail invitations and password reset with single-use, hashed, expiring tokens in the URL fragment; links redacted after delivery | Done |
| Portal **My organization** for customer admins (`customer_manager`): invite users or admins in their own org only, change roles, suspend, require MFA; enforced by app checks and RLS | Done |
| Forced MFA enrolment when org/system policy requires it; **My account** page with voluntary MFA; "Forgot password?" on both sign-in screens | Done |

## Phase 6 — Engineering basics ✅ (delivered 20 Nov 2026)

Positioning decision (20 Nov 2026): CSLMS is a **specialised, governed lifecycle platform for regulated customers**, not a general-purpose tracker. Next: Phase 8 (enterprise: SSO OIDC/SAML + SCIM, Slack/Teams, Jira/CSV import, GDPR export/erasure/retention, scale and penetration test). Phase 7 (custom fields, configurable workflows) is deferred until there is demand; when built, compliance guards stay non-removable. Phase 9: service desk (e-mail-to-ticket, knowledge base, CSAT) and AI assistance.

| Deliverable | Status |
|---|---|
| Staff create work items (internal epic/story/task/sub-task, or on behalf of a customer) from **+ New** anywhere in the workspace | Done |
| Internal items start ready for planning (F-19); engineering leads prioritise internal work (F-20) | Done |
| **Backlog** page: ranked backlog (drag-and-drop and keyboard ↑/↓), sprint cards, drag items into or out of sprints, create / start / complete sprints, multi-select "move to sprint"; epics excluded from the ranked list | Done |
| Hierarchy on the item page: parent link, child items with roll-up progress (items and points, all levels), **+ Add story/task/sub-task** | Done |
| Collaboration: watch/unwatch with watcher count; staff watchers notified of comments and status changes; **@mentions** with type-ahead (staff only; mentioned people become watchers and are notified, access re-checked per recipient) | Done |
| Safe Markdown in descriptions and comments (workspace and portal): no raw HTML, only https/mailto links, work-item keys linked in the workspace only | Done |
| Labels: internal-only, validated slugs, editable on the item, filter in Search, project label suggestions | Done |
| **Bulk actions** in Search (assign, priority, add/remove label, status change): each item checked against permissions and workflow guards and audited separately; per-item failure report | Done |
| **Saved filters** in Search: personal or shared with the team | Done |
| **Time logging**: entries per item (staff-only, RLS), no future dates, max 24 h/day, 60-day edit window, own-entry delete, all audited; **Time** page with personal and team views (team requires `report.time`) and CSV export | Done |

## Phase 7 — Configurability ✅ (delivered 21 Nov 2026)

Goal: let each project capture its own data and tighten its own process **without weakening the compliance core**. The fixed transition matrix and its guards (CCB approval, linked PR, passing QA evidence, separation of duties, release manifest, reopen window) are never removable; project rules can only *add* requirements or *narrow* who may act.

**Progress checklist** (update after each finished item; resume from the first unchecked one):

- [x] 7.1 Custom fields — **done 21 Nov 2026** (migration 0021; customers cannot even see that internal fields exist; automated intake (e-mail, QA defects) exempt from required fields; 1 test): per-project definitions (text, long text, number, date, single/multi select, checkbox, https link, staff user), optional per item type, required on create, internal or customer-visible (internal values hidden from customers by RLS), customer-editable option; values validated by type, set on create and on the item page, filter in Search, every change audited; definitions archived, never deleted; field type fixed once created
- [x] 7.2 Project workflow rules — **done 21 Nov 2026** (migration 0021; enforced inside the single `transition()` path; optimistic lock on edits; a field the rules require cannot be archived; 1 test) (overlay on the fixed FSM): staff-facing status labels; per transition — disable (only if every status can still reach an end state and customer reopen rights stay intact), narrow the allowed roles (subset only), require a reason, require custom fields; required fields on entering a status; versioned with history, validated before save, audited; system automation (SCM/deploy webhooks) keeps using the base rules
- [x] 7.3 Admin and item UI — **done 21 Nov 2026** (Admin → Master data → project: Custom fields + Workflow rules with validate-before-save and history; item page Details card; workspace and portal create forms; Search `field=value` filter and saved filters; staff status labels on item, history and Search): Fields and Workflow editors in the project settings; custom fields on the item page, create forms (workspace and portal) and Search; transition buttons respect project rules and labels
- [x] 7.4 Tests, docs and live check — **done 21 Nov 2026** (2 backend tests; 132 total; live: demo project CORE has fields Affected site / Root cause / Regulatory impact and rules v1 "UAT" label + root cause before resolving; customer view verified in a real browser)

## Phase 8 — Enterprise readiness ✅ (delivered 21 Nov 2026)

Goal: pass a regulated customer's IT security review and procurement. Order chosen so the first questions in a security review (identity, data protection) are answered first. Phase 9 (service desk + AI) follows; Phase 7 stays deferred.

**Progress checklist** (update after each finished item; resume from the first unchecked one):

- [x] 8.1 Single sign-on (OIDC) — **done 21 Nov 2026** (migration 0010; 6 tests; real-browser flow verified against the dev-profile mock IdP at http://host.docker.internal:8090/acme, demo user sara@acme-sso.example): per-organisation identity provider (Entra ID / Okta / Google / any OIDC), auth-code + PKCE, state/nonce, ID-token validation via JWKS, home-realm discovery by e-mail domain, link to existing invited/active users only, optional "SSO required" per org (passwords disabled for that org), audit of every SSO sign-in; local mock IdP for tests and demo
- [x] 8.2 Automatic provisioning (SCIM 2.0) — **done 21 Nov 2026** (migration 0011; 3 tests replaying Entra ID requests; live through nginx at /scim/v2; token management in admin console, staff settings and the portal's My organization): per-organisation SCIM tokens; Users create/update/deactivate; Groups mapped to CSLMS roles; deactivation revokes sessions immediately; all audited
- [x] 8.3 GDPR — data subject export — **done 21 Nov 2026** (self-service in My account, admins in the user dialog; signed manifest + verify endpoint; 2 tests; live export verified): everything held about a person (profile, tickets reported, comments, attachments metadata, time, audit entries about them) as a signed JSON + CSV archive; admin and customer-admin initiated; audited
- [x] 8.4 GDPR — erasure and retention — **done 21 Nov 2026** (migration 0012; anonymisation keeps business records and the audit chain intact; legal hold on people and organisations; hourly worker retention; 3 tests; see F-21): anonymise a person (name/e-mail/free-text authored) without breaking the audit hash chain (pseudonymous ids); per-data-type retention policies enforced by the worker; legal hold
- [x] 8.5 Chat notifications — **done 21 Nov 2026** (migration 0013; on the existing webhook pipeline with retries; Slack text / Teams Adaptive Card; host allow-list; URL stored encrypted and shown masked; project filter; Send test; 2 tests): Slack and Microsoft Teams incoming-webhook channels per project/customer, event selection, signed/secret URLs stored encrypted, customer-safe filtering
- [x] 8.6 Import — **done 21 Nov 2026** (migration 0014; dry run, idempotent, Jira preset tolerant of missing optional columns; status set as an audited import step; comments as internal notes; 4 tests; real-browser import verified): CSV import (preview, field mapping, dry run) and Jira import (issues, comments, attachments, links, history) into a project, idempotent, audited
- [x] 8.7 SAML 2.0 — **done 21 Nov 2026** (migration 0015; SP-initiated Redirect/POST; signxml verification using only the verified XML; InResponseTo, audience, recipient, destination, time windows; hardened parser; SP metadata; admin card supports OIDC or SAML; 2 tests covering tampering, signature wrapping, wrong key, audience, expiry, unsolicited and replay)
- [x] 8.8 Scale and assurance — **done 21 Nov 2026**: 5,500 human-paced users load-tested (0 errors; nginx keep-alive defect found and fixed, doubling read throughput; p95 targets NOT certified on a laptop — needs separate nodes, see 07 §4); Helm PodDisruptionBudgets, optional API autoscaling, node spreading, worker count (lint + render verified; real cluster still to run); off-host WAL + base backups to S3 via the `offsite` service, retrieval verified; ZAP re-run 0 failures; pen-test pack `08-security-pack.md`. Original scope: load test toward the 5,500-user target, HA reference deployment (Helm on a local Kubernetes), off-host WAL/backup archive (S3-compatible), security hardening pass and pen-test preparation pack

Next step: Phase 9 (service desk + AI).

## Phase 9 — Service desk and AI assistance ✅ (delivered 21 Nov 2026)

Goal: let a small support team serve many regulated customers with less effort, without weakening the governance built so far. AI features are **off by default**, enabled per organisation, and never see internal-only data of another tenant.

**Progress checklist** (update after each finished item; resume from the first unchecked one):

- [x] 9.1 Notification preferences — **done 21 Nov 2026** (migration 0016; My account card; 1 test): per user, per event category, e-mail on/off (in-app always kept); security mail (invites, resets) cannot be switched off
- [x] 9.2 Canned responses — **done 21 Nov 2026** (migration 0017; server-side placeholders; picker + manager in the reply box; 1 test): staff reply templates (global or per project), placeholders, inserted into the reply box; internal or customer-facing
- [x] 9.3 Satisfaction surveys (CSAT) — **done 21 Nov 2026** (migration 0018; survey e-mail on release/close; portal stars; low-score alert to support managers; dashboard KPI; 1 test): one-click 1–5 rating + comment when a request is closed or released; portal rating; dashboard CSAT score
- [x] 9.4 Knowledge base — **done 21 Nov 2026** (migration 0019; RLS limits customers to published public articles of subscribed products; revisions; suggestions; links; portal Help center, workspace Knowledge; 1 test): articles (draft → published, customer-visible or internal, per product), portal search and suggested articles while raising a request (deflection), link articles to items
- [x] 9.5 E-mail-to-ticket — **done 21 Nov 2026** (migration 0020; signed webhook; DKIM/SPF required by default; known active customer senders only; threading by key with tenant check; quoted text stripped; idempotent; attachments via the portal checks; relay script for IMAP / MTA pipe; mail log in Integrations; 1 test + live relay run): inbound mail webhook (signed) creates requests and threads replies by item key; only known, active customer users of subscribed organisations; attachments
- [x] 9.6 AI assistance — **done 21 Nov 2026** (Claude Opus 5.5 by default via the official `anthropic` SDK 1.17; platform switch off by default + per-organisation consent, which customer admins control; staff-only summary / triage / reply draft with structured JSON output; secrets redacted; reply drafts see only customer-visible content and public KB articles; server-side refusal fallback; every call audited without content; 1 test with a fake client — no live API call made): thread summary, triage suggestion, reply draft; provider abstraction (Claude), redaction of secrets, audit of every AI call, no training on customer data

Next step: none — Phases 5–9 delivered. Not in Phase 7: custom fields in CSV/Jira import mapping and in exports; per-project customer stage names (kept fixed on purpose, PORT-04).
