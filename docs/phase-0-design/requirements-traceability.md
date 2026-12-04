# CSLMS — Requirements Inventory & Traceability Matrix

| Item | Value |
|---|---|
| Source baseline | `CSLMS_Functional_Scope_Document_v1.0.docx` (4 Nov 2026), Master Development Prompt v1.0 |
| Matrix version | 0.1 (Phase 0 draft, for approval) |
| Status of every row | **Planned**. No requirement is implemented yet; no tests exist yet. |

## How to read this matrix

* **Scope IDs** (`FR-*`, `NFR-*`, `AT-*`) are copied verbatim from the scope document and never renumbered.
* **Derived IDs** are assigned in Phase 0 to requirements that the scope document states in prose without an ID, so nothing is silently dropped:
  `AZ` authorization (§3.2–3.3), `ROLE` (§3.1), `WF` workflow (§5.1–5.4), `BR` business rules (§5.5), `NTF` notification events (§6.1), `INT` integrations (§6.2), `API` (§6.3), `SRCH` search (§7.1), `DSH` dashboards (§7.2), `RPT` reporting (§7.3), `DM` data principles (§8.2), `PRV` privacy (§9.3), `LIC` licensing (§10.2), `TOP`/`ENV` topology & environments (§10.3–10.4), `MP` Master-Prompt-only constraints.
* **Phase** = build phase from the Master Prompt (P1 foundation … P8 hardening). **P9** = post-MVP increment.
* **Release**: `MVP` = first production release (all *Must* items plus selected *Should* items); `R2` = next increment. Nothing is deleted. R2 items stay here until delivered or formally descoped through change control.
* **Module** codes are defined in `architecture.md` §3.
* **Verification** names the acceptance test (`AT-xx`) and the automated test suites that will prove the row: `U` unit, `I` integration, `A` API/permission, `ISO` tenant-isolation negative test, `E2E` browser, `R` reporting-leak, `P` performance, `ACC` accessibility, `OPS` backup/migration drill.

### Counts

| Group | Rows | Must | Should | Could | Target / other |
|---|---|---|---|---|---|
| Functional (FR-*) | 86 | 61 | 24 | 1 | – |
| Non-functional (NFR-*) | 18 | 13 | 1 | – | 4 (baseline/target rows) |
| Acceptance tests (AT-*) | 15 | – | – | – | – |
| Derived (ROLE…MP) | 115 | treated as Must unless noted | | | |

_Coverage check (scripted, 4 Nov 2026): all 119 IDs in the scope document appear in this matrix, and every row's priority matches the source._

---

## 1. Functional requirements (scope §4)

### 4.1 Identity, organization and user administration

| ID | Summary | Pri | Module | Depends on | Acceptance criteria | Phase | Rel | Verification |
|---|---|---|---|---|---|---|---|---|
| FR-IAM-01 | Local accounts + OIDC/OAuth2 or SAML external IdP | Must | IAM | DM-01 | Local login works with no IdP configured. An OIDC provider (e.g. Keycloak) can be enabled by config. IdP group→role mapping never grants scope outside mapped orgs (INT-02). SAML adapter behind the same interface. | P2 (local, OIDC) · P6 (SAML) | MVP | U, A, I (Keycloak container), ISO |
| FR-IAM-02 | Orgs/customers, contacts, teams, products, projects and their mappings | Must | ORG, CAT | DM-03 | CRUD with audit. A mapping change takes effect on the next request. Deleting a mapped entity is blocked or soft-deletes. | P2 | MVP | U, A, ISO |
| FR-IAM-03 | Invite, activate, suspend, deactivate, reset, recover | Must | IAM | NTF | Invite tokens are single-use, expiring and hashed at rest. Suspension revokes sessions/tokens (AT-13). Reset does not reveal whether an account exists. | P2 | MVP | U, A, E2E, AT-13 |
| FR-IAM-04 | Password policy, MFA for privileged users, session expiry/revocation | Must | IAM | AZ-09 | Policy configurable (length, breach-list check offline). TOTP and WebAuthn MFA enforced for privileged roles. Idle and absolute timeouts. Admin can revoke all sessions for a user. | P2 | MVP | U, A, E2E |
| FR-IAM-05 | Record terms/consent acceptance with version and timestamp | Should | IAM | – | Users are blocked until they accept the current terms version when the org requires it. Acceptance is stored immutably. | P2 | MVP | U, A |
| FR-IAM-06 | Access review reports: inactive, privileged, orphaned, role changes | Must | IAM, RPT | AUD-03 | Report lists users by last login, privileged grants, users with no org/role and role-change history. Exportable with audit (DAT-01). | P2 (data) · P7 (report) | MVP | A, R |

### 4.2 Customer portal and request intake

| ID | Summary | Pri | Module | Depends on | Acceptance criteria | Phase | Rel | Verification |
|---|---|---|---|---|---|---|---|---|
| FR-PORT-01 | Branded, responsive portal with org-aware login, accessible navigation | Must | PORTAL-UI, ORG | FR-IAM-01 | Per-org logo and colours from config. Login works at 360 px width. Keyboard-only navigation passes axe checks (NFR-ACC-01). | P3 | MVP | E2E, ACC |
| FR-PORT-02 | Submit Requirement, Enhancement, Change, Defect, Incident, Service Request | Must | WI | FR-WI-01 | Each type is creatable by Customer Requester. Owning org is derived from the principal, never from the payload (AZ-02). | P3 | MVP | A, E2E, AT-04, ISO |
| FR-PORT-03 | Configurable forms per type: mandatory, help text, validation, conditional fields | Must | WI, ADM | FR-WI-03 | Field rules are evaluated identically on client and **server**; the server is authoritative. Conditional-required fields are enforced by the API. | P3 | MVP | U, A |
| FR-PORT-04 | Unique human-readable IDs + submission confirmation | Must | WI, NTF | DM-01, D-007 | ID is unique, allocated transactionally, and does not reveal other tenants' volumes (D-007). Confirmation email + on-screen receipt. | P3 | MVP | U, I, AT-04 |
| FR-PORT-05 | Customer view of status, public comments, next steps, contact (if allowed), target dates, resolution | Must | WI, PORTAL-UI | MP-04 | Customer serializer exposes only customer-visible fields. Internal status is mapped to customer label (DM-07). | P3 | MVP | A, ISO, AT-03 |
| FR-PORT-06 | Customers add comments, attachments, evidence after submission | Must | WI | NFR-SEC-06 | Allowed only while the workflow permits. Uploads are scanned/validated. Customer content is always customer-visible. | P3 | MVP | A, ISO |
| FR-PORT-07 | Customer approvers accept/reject designated requests with reason | Must | APR | WF-06 | Only an assigned customer approver of the same org may decide. Reason is mandatory on reject. Decision is bound to the revision (WF-06). | P4 | MVP | A, ISO, E2E |
| FR-PORT-08 | Draft, submit, cancel, reopen, withdraw per policy | Should | WI, WF | WF engine | Actions are workflow transitions with policy guards (e.g. reopen window N days). | P4 | MVP | U, A |
| FR-PORT-09 | Customer list views, saved filters, export of permitted records only | Must | RPT, WI | SRCH-05, DAT-01 | Lists, counts and exports are filtered server-side before pagination. Export is audited. | P3 (lists) · P7 (export) | MVP | A, ISO, R, AT-02 |
| FR-PORT-10 | KB articles and similar-request suggestions before submit | Should | KB, SRCH | FR-KB-03 | Suggestions come only from the user's own org records and customer-visible articles. No cross-tenant similarity hints. | P6 | MVP | A, ISO |

### 4.3 Request, issue and work-item management

| ID | Summary | Pri | Module | Depends on | Acceptance criteria | Phase | Rel | Verification |
|---|---|---|---|---|---|---|---|---|
| FR-WI-01 | Configurable types: Requirement, Enhancement, Change, Incident, Service Request, Defect, Task, Test, Risk, Release | Must | WI | D-008 | All 10 types seeded. Admin can add types. Release and Test Case use type-specific extension tables (D-008). | P3 (+P6 ext.) | MVP | U, A |
| FR-WI-02 | Core fields: ID, title, description, type, status, priority, severity, product, project, owning customer, reporter, assignee, dates, tags | Must | WI | DM-01 | DB constraints for required fields (BR-01). Severity applies to configured types only. | P3 | MVP | U, I |
| FR-WI-03 | Custom fields: text, number, date, single/multi-select, user, URL, boolean | Must | WI, ADM | – | Typed storage with validation. Each field has a visibility class (public/internal/restricted). Fields are queryable in the query builder. | P3 | MVP | U, A, R |
| FR-WI-04 | Comments, internal notes, attachments, watchers, @mentions, work logs, timeline | Must | WI | AZ-05 | Internal is the default visibility. A customer watcher never receives internal events. @mention autocomplete is permission-filtered. | P3 | MVP | A, ISO, AT-03 |
| FR-WI-05 | Links: parent/child, blocks, duplicates, relates, derived-from, implements | Must | WI | BR-07 | Link previews are filtered by viewer permission. A cross-tenant link is invisible to customers (D-010). | P3 | MVP | A, ISO |
| FR-WI-06 | Duplicate detection by search + manual link; merge preserves references/audit | Should | WI, SRCH | SRCH-01 | P5: trigram/FTS suggestions within the permitted scope, plus manual link. P9: merge (tombstone + redirect, never across tenants). | P5 / P9 | MVP (detect) · R2 (merge) | A, ISO |
| FR-WI-07 | Bulk edit/assign/transition with permission checks and preview | Should | WI | AZ-14 | Per-row authz evaluation. Dry-run preview. Async above threshold. Single audit batch ID. | P5 | MVP | A, ISO, I |
| FR-WI-08 | Soft delete/archive with recovery and retention; restricted audited hard delete | Must | WI, ADM | FR-DAT-03 | Deleted records are excluded from all channels. Restore is possible within retention. Hard delete needs an elevated permission and dual control. | P3 | MVP | A, ISO |
| FR-WI-09 | Ownership transfer/reassignment with reason for sensitive transitions | Should | WI, WF | – | Reason is required where configured. The owning **tenant** is not changed by this action (D-009). | P3 | MVP | U, A |

### 4.4 Triage, support desk and SLA

| ID | Summary | Pri | Module | Depends on | Acceptance criteria | Phase | Rel | Verification |
|---|---|---|---|---|---|---|---|---|
| FR-SUP-01 | Intake queues, triage board, filters, bulk-safe operations | Must | SLA, WI | FR-WI-07 | Queue membership drives visibility for Support Agents. Board operations reuse the bulk service. | P5 | MVP | A, E2E |
| FR-SUP-02 | Classify, duplicate check, severity/priority, product routing, assignment | Must | SLA | FR-WI-06 | Routing rules evaluate on submit and on reclassify. Every assignment is audited. | P5 | MVP | U, A |
| FR-SUP-03 | SLA calendars, business hours, holidays, response/resolution targets by customer, contract tier, priority | Must | SLA | D-012 (ServiceAgreement) | Deterministic calculator unit-tested across DST, holidays and midnight boundaries. | P5 | MVP | U (property-based), AT-07 |
| FR-SUP-04 | Pause/resume on configured statuses with reason | Must | SLA, WF | WF engine | Pause intervals are stored. Elapsed time excludes them. Reason is captured. | P5 | MVP | U, AT-07 |
| FR-SUP-05 | Escalate approaching/overdue SLA to lead and managers | Must | SLA, NTF | COM-04 | Each threshold fires once per rule per clock (idempotency key). | P5 | MVP | I, AT-07 |
| FR-SUP-06 | Record first response, resolution time, reopen count, waiting time, breach reason | Must | SLA | RPT-05 | Metrics are stored on the clock record and match the definitions in `reporting-metrics.md`. | P5 | MVP | U, R |
| FR-SUP-07 | Canned replies/resolution templates; actual sent content retained | Should | SLA, NTF | – | History stores the rendered text, not a template reference. | P5 | MVP | U |
| FR-SUP-08 | Customer-facing resolution summary separate from internal technical resolution | Must | WI | MP-04 | Two fields with different visibility classes. Closure requires the customer summary (BR-04). | P3 | MVP | A, ISO |

### 4.5 Requirements and product backlog

| ID | Summary | Pri | Module | Depends on | Acceptance criteria | Phase | Rel | Verification |
|---|---|---|---|---|---|---|---|---|
| FR-REQ-01 | Problem, value, rationale, stakeholders, story, acceptance criteria, dependencies, attachments | Must | REQ | FR-WI-03 | Requirement type ships with these fields. Acceptance criteria are structured (list). | P6 | MVP | U, A |
| FR-REQ-02 | Prioritisation by value/urgency/effort/risk/alignment with configurable scales | Must | REQ, ADM | – | Scoring model is configurable. Computed score is stored with the model version. | P6 | MVP | U |
| FR-REQ-03 | Backlog, ranking, grouping, labels, milestones, release target | Must | REQ | – | Rank is stable under concurrent reorder (lexorank-style key). | P6 | MVP | U, I |
| FR-REQ-04 | Link requirement to tasks, defects, tests, release, source customer request | Must | REQ, WI | FR-WI-05 | Traceability view renders the full chain with permission filtering (Phase 6 exit). | P6 | MVP | A, E2E |
| FR-REQ-05 | Revision history of text/criteria; diff since approval | Must | REQ, APR | WF-06 | Each revision is immutable. Diff between approved revision and current is shown. | P4 (revisioning) · P6 (UI) | MVP | U, A |
| FR-REQ-06 | Baseline/snapshot of approved requirements per release/milestone | Should | REQ | FR-REQ-05 | Baseline = frozen set of (item, revision) pairs. | P9 | R2 | U |
| FR-REQ-07 | Requirement status set (Draft…Closed), configurable | Must | REQ, WF | WF engine | Seeded workflow definition, editable through a workflow version. | P4 | MVP | U |

### 4.6 Change control and approval

| ID | Summary | Pri | Module | Depends on | Acceptance criteria | Phase | Rel | Verification |
|---|---|---|---|---|---|---|---|---|
| FR-CHG-01 | Change reason, current vs proposed, benefit, urgency, impacted products/customers, risks, deps, rollback | Must | APR | FR-WI-03 | Change Request type fields. "Impacted customers" is internal-only (it would disclose other tenants). | P4 | MVP | A, ISO |
| FR-CHG-02 | Impact assessment: effort, cost, architecture, security/privacy, integrations, migration, testing, schedule | Must | APR | – | Impact assessment is a linked sub-record and is required before the Pending Approval transition (BR-05). | P4 | MVP | U, A |
| FR-CHG-03 | Approval policies by type, risk, priority, product, contract; sequential/parallel | Must | APR, ADM | WF engine | Policy matrix evaluates to an ordered set of approval steps (all-of / any-of / N-of). | P4 | MVP | U (table-driven) |
| FR-CHG-04 | Capture decision, approver, timestamp, comments, decision version, delegated authority | Must | APR, AUD | WF-08 | The Decision row is immutable and references the revision ID and the delegation ID if used. | P4 | MVP | U, A |
| FR-CHG-05 | Block implementation before approvals unless the emergency policy is invoked | Must | APR, WF | WF-04 | Transition guard is enforced in the service layer. API and bulk paths are tested. | P4 | MVP | A, AT-05 |
| FR-CHG-06 | Emergency change: justification, emergency approver, retrospective review, follow-ups | Must | APR | FR-CHG-05 | Separate permission. A retrospective review task is auto-created with a due date. Overdue reviews are escalated. | P4 | MVP | U, A |
| FR-CHG-07 | Material change invalidates/re-runs approvals per rules | Must | APR | FR-REQ-05 | "Material" is defined per policy as a list of fields. Editing one marks the decisions stale and returns the item to Pending Approval. | P4 | MVP | U, AT-06 |
| FR-CHG-08 | Rejected, deferred, withdrawn, superseded with reason and links | Must | APR, WI | – | Resolution code and reason are required. Superseded requires a link. | P4 | MVP | U |

### 4.7 Development planning and execution

| ID | Summary | Pri | Module | Depends on | Acceptance criteria | Phase | Rel | Verification |
|---|---|---|---|---|---|---|---|---|
| FR-DEV-01 | Create tasks from approved requirements/changes with traceability | Must | DEV | FR-CHG-05 | Creating a task from an unapproved source is blocked. An `implements` link is auto-created. | P6 | MVP | A |
| FR-DEV-02 | Backlog, sprint/iteration or kanban boards, estimates, assignees, deps, milestones | Should | DEV | FR-REQ-03 | Board columns map to workflow states. Drag = transition through the service layer. | P6 | MVP | E2E |
| FR-DEV-03 | Planned vs actual effort, role-based visibility | Should | DEV | FR-WI-04 | Work-log fields are restricted-visibility. | P9 | R2 | A |
| FR-DEV-04 | Link commits, MRs, builds, CI results via provider-neutral URLs/webhooks/API | Should | INTEG | INT-03 | Generic signed inbound webhook + Forgejo/GitLab/Jenkins payload mappers. Unknown item keys are ignored silently. | P6 | MVP | I, A |
| FR-DEV-05 | Code-review checklist and implementation notes; no source code stored | Should | DEV | – | Checklist template per project. Notes are internal by default. | P6 | MVP | U |
| FR-DEV-06 | WIP limits and configurable transitions | Could | DEV | FR-DEV-02 | Soft and hard WIP limits per column. | P9 | R2 | U |

### 4.8 QA, test management and acceptance

| ID | Summary | Pri | Module | Depends on | Acceptance criteria | Phase | Rel | Verification |
|---|---|---|---|---|---|---|---|---|
| FR-QA-01 | Reusable versioned test cases with steps, expected results, preconditions | Must | QA | D-008 | A test case revision is immutable once used in a run. | P6 | MVP | U |
| FR-QA-02 | Test runs tied to build/release; pass/fail/blocked/skipped, tester, time, evidence | Must | QA | FR-REL-01 | A result references the test-case revision. Evidence attachments are internal by default. | P6 | MVP | U, A |
| FR-QA-03 | Link failed tests to defects and originating requirement/change | Must | QA, WI | FR-WI-05 | "Create defect" from a failed result pre-links both. | P6 | MVP | A, AT-08 |
| FR-QA-04 | Regression checklist and release acceptance criteria | Must | QA, REL | – | Regression suite = tagged set of test cases attached to a release. | P6 | MVP | U |
| FR-QA-05 | Block release closure when mandatory tests/approvals are incomplete unless waiver | Must | REL, QA | WF-04 | Release gate guard. Waiver needs a separate permission plus reason, is audited and is shown on the release. | P6 | MVP | A, AT-08 |
| FR-QA-06 | Customer acceptance/rejection and evidence | Should | QA, APR | FR-PORT-07 | Uses the customer-approver step type. | P6 | MVP | A, ISO |

### 4.9 Release and deployment management

| ID | Summary | Pri | Module | Depends on | Acceptance criteria | Phase | Rel | Verification |
|---|---|---|---|---|---|---|---|---|
| FR-REL-01 | Product/version/release records: scope, dates, status, owner, environment | Must | REL | CAT | Release is a work-item type plus an extension table. Environments are reference data. | P6 | MVP | U |
| FR-REL-02 | Link release contents to requirements, changes, defects, tasks, test runs, notes | Must | REL | FR-WI-05 | Release-membership link type. Contents view is permission-filtered. | P6 | MVP | A |
| FR-REL-03 | Readiness checklist: approvals, QA, known issues, migration, backup, rollback | Must | REL | FR-QA-05 | Checklist items computed (from data) or attested (by a person). | P6 | MVP | U |
| FR-REL-04 | Release states Planned → … → Closed, incl. Rolled Back | Must | REL, WF | WF engine | Seeded workflow. | P6 | MVP | U |
| FR-REL-05 | Deployment record: time, env, operator, result, evidence, incident/rollback links | Should | REL | – | Deployment rows can be appended manually or by a CI webhook. | P6 | MVP | A, I |
| FR-REL-06 | Customer-safe release notes, no internal/other-customer content | Must | REL | MP-04 | Notes are generated per tenant from customer-visible fields of items that tenant can see, plus general items flagged public. Covered by AT-09 golden tests. | P6 | MVP | A, ISO, AT-09 |

### 4.10 Knowledge base and communication

| ID | Summary | Pri | Module | Depends on | Acceptance criteria | Phase | Rel | Verification |
|---|---|---|---|---|---|---|---|---|
| FR-KB-01 | Categorised articles, FAQs, known errors, workarounds, guides | Should | KB | – | Article types and categories. Markdown sanitised on render. | P6 | MVP | U |
| FR-KB-02 | Draft/review/publish/retire lifecycle + version history | Should | KB, WF | WF engine | Workflow-driven, with immutable versions. | P6 | MVP | U |
| FR-KB-03 | Internal-only or customer-visible articles with customer/product targeting | Should | KB | AZ-04 | Targeted articles are invisible (404) to non-targeted orgs. | P6 | MVP | A, ISO |
| FR-COM-01 | Email on submit, assign, status, approval, comment, SLA warning, resolution | Must | NTF | NTF-01…07 | Each event type has a template and a recipient rule. Covered by integration tests with Mailpit. | P3 (basic) · P5 (full) | MVP | I, AT-03 |
| FR-COM-02 | Templates with safe links; no confidential content in email by default | Must | NTF | PRV-03 | Default templates contain ID, title (configurable) and a link only. Links are plain app URLs that require login (no bearer tokens in the URL). | P3 | MVP | U, ISO |
| FR-COM-03 | User-managed notification preferences/subscriptions | Should | NTF | – | Mandatory notifications (security, approvals assigned) cannot be disabled. | P5 | MVP | U |
| FR-COM-04 | Delivery status, retry, storm prevention | Should | NTF | MP-07 | Exponential retry, dead-letter, per-recipient digest and rate cap. | P5 | MVP | I |

### 4.11 Administration and configuration

| ID | Summary | Pri | Module | Depends on | Acceptance criteria | Phase | Rel | Verification |
|---|---|---|---|---|---|---|---|---|
| FR-ADM-01 | Configure types, fields, statuses, transitions, priorities, severities, categories, validation | Must | ADM, WF | – | All via admin UI and API. Changes are versioned (WF-09). | P3 (types/fields) · P4 (workflow) | MVP | U, A |
| FR-ADM-02 | Routing rules, approval matrices, SLA policies, calendars, escalations | Must | ADM | FR-CHG-03, FR-SUP-03 | Configuration is validated before activation (e.g. no unreachable states). | P4 / P5 | MVP | U |
| FR-ADM-03 | Customer/project/product hierarchy; customer-visible vs internal field definitions | Must | ADM, ORG | FR-WI-03 | Changing a field visibility class is an elevated, audited action (AZ-14). | P2 / P3 | MVP | A |
| FR-ADM-04 | Config export/import, versioned history | Should | ADM | – | JSON bundle with schema version. Import supports dry-run. | P8 | MVP | U, I |
| FR-ADM-05 | Test/sandbox env + documented config promotion | Should | ADM, OPS | FR-ADM-04 | Runbook + bundle promotion tested between two Compose stacks. | P9 | R2 | OPS |
| FR-ADM-06 | Maintenance banner, read-only mode, scheduled notices | Should | ADM | – | Read-only mode rejects all mutations with HTTP 503 and a clear message. Reads keep working. | P8 | MVP | A |

### 4.12 Audit, data management and portability

| ID | Summary | Pri | Module | Depends on | Acceptance criteria | Phase | Rel | Verification |
|---|---|---|---|---|---|---|---|---|
| FR-AUD-01 | Actor, time, action, record, before/after for sensitive fields, IP where lawful, correlation ID | Must | AUD | MP-08 | Every audited action writes one append-only row in the same transaction as the change. | P1 (infra) · P2+ | MVP | U, I |
| FR-AUD-02 | Append-only to ordinary admins; tampering detectable and restricted | Must | AUD | D-013 | App DB role has INSERT/SELECT only. Trigger blocks UPDATE/DELETE. Hash chain is verifiable by a CLI command. | P1 / P2 | MVP | I (attempted tamper is detected) |
| FR-AUD-03 | Login, access-denied, role change, export, approval, privileged events | Must | AUD | – | Event catalogue in `security.md`. Each event has a test. | P2+ | MVP | A |
| FR-DAT-01 | CSV/JSON exports with permission enforcement, logging, field selection | Must | RPT | AZ-06 | Export runs the same compiled query as the UI, as the requesting principal. Formula injection neutralised in CSV. | P7 (P3 basic CSV for portal lists) | MVP | ISO, R, AT-02 |
| FR-DAT-02 | Validated CSV/JSON import, dry-run, error report, dedupe, rollback plan | Should | ADM | – | All-or-nothing transaction by default (AT-11). | P8 | MVP | I, AT-11 |
| FR-DAT-03 | Retention, legal hold, archive, approved deletion/anonymisation | Should | ADM, AUD | – | Retention policy per type. Legal hold overrides it. Anonymisation keeps the audit skeleton. | P8 | MVP | I |
| FR-DAT-04 | Reference data + data-quality checks (required fields, invalid transitions, orphaned links) | Must | ADM | – | Scheduled data-quality job with a report. | P8 | MVP | I |

## 2. Non-functional requirements (scope §9)

| ID | Summary | Pri / baseline | Module | Acceptance criteria | Phase | Rel | Verification |
|---|---|---|---|---|---|---|---|
| NFR-SEC-01 | Tenant isolation & authz on every query, mutation, search, export, download | Must | AZ (all) | 100% of resource endpoints have ISO tests (enumerated by a CI check that fails if an endpoint has none). | P2→P8 | MVP | ISO, AT-01/02 |
| NFR-SEC-02 | TLS everywhere; encrypted backups and sensitive storage at rest where supported | Must | OPS | TLS at proxy plus internal TLS option. Backups encrypted (restic/pgBackRest encryption). | P1 / P8 | MVP | OPS |
| NFR-SEC-03 | Adaptive password hashing; no plaintext or secret logging | Must | IAM | Argon2id (argon2-cffi). Log-scrubbing filter tested. | P2 | MVP | U |
| NFR-SEC-04 | MFA for privileged roles; session timeout & revocation | Must | IAM | See FR-IAM-04. | P2 | MVP | A, E2E |
| NFR-SEC-05 | OWASP Top 10 protections | Must | all | ASVS L2 checklist mapped in `security.md`. | P1→P8 | MVP | A, ISO |
| NFR-SEC-06 | Upload size/type validation, outside web root, optional FOSS malware scan | Must | WI, OPS | Magic-byte sniffing + allowlist. Files stored outside the static root and served via authorised X-Accel-Redirect. ClamAV optional. | P3 | MVP | A, I |
| NFR-SEC-07 | Secrets via environment/secret injection; none in repo/images | Must | OPS | gitleaks/trufflehog-style scan in CI (tool TBD by license). Images contain no secrets. | P1 | MVP | CI |
| NFR-SEC-08 | Security event logs, review, retention, alerting | Must | AUD | Security events stream + alert rules (Prometheus/Alertmanager optional). | P2 / P8 | MVP | I |
| NFR-SEC-09 | Dependency, container and license scanning in CI; SBOM per release | Must | OPS | CycloneDX SBOM + license gate fail the build on a disallowed license (AT-14). | P1 | MVP | CI, AT-14 |
| NFR-SEC-10 | Vulnerability reporting, patch procedures, severity-based remediation targets | Must | OPS | `SECURITY.md` + targets (default: Critical 7 d, High 30 d, Medium 90 d). | P1 / P8 | MVP | Doc review |
| NFR-PERF-01 | Planning load + documented scale test | Baseline 500 concurrent sessions (to confirm) | OPS | Locust (MIT) or k6 (AGPL, used only as a test tool) scenario at target load. | P8 | MVP | P |
| NFR-PERF-02 | p95 < 2 s common list/search | Baseline | all | Measured on a synthetic dataset of agreed size (D-015). | P8 | MVP | P |
| NFR-PERF-03 | Long reports/exports async with notification | Must | RPT | Exports over a threshold run as jobs. Interactive p95 unaffected during export (Phase 7 exit). | P7 | MVP | P, I |
| NFR-AVL-01 | Health/readiness, structured logs, metrics, alerts | Must | OPS | `/healthz`, `/readyz`, `/metrics` (protected). JSON logs with correlation ID. | P1 | MVP | I |
| NFR-BCP-01 | RPO/RTO defined; backup and restore tested | Baseline RPO 24 h / RTO 8 h | OPS | Restore drill into an isolated stack passes integrity checks (AT-12). | P8 | MVP | OPS, AT-12 |
| NFR-MNT-01 | Versioned migrations, rollback strategy, upgrade path | Must | OPS | Expand/contract migration policy. Upgrade rehearsal from the previous release. | P1 / P8 | MVP | OPS |
| NFR-ACC-01 | WCAG 2.2 AA target, keyboard, focus, contrast | Target | UI | axe-core in E2E for core flows, plus a manual keyboard audit. | P1→P8 | MVP | ACC |
| NFR-LOC-01 | Timezone, date format, i18n labels; English first | Should | UI, core | i18n framework from P1. All strings externalised. User timezone setting. | P1 | MVP | U |

## 3. Derived requirements (prose sections of scope + Master Prompt)

### Roles (§3.1)

| ID | Requirement | Module | Acceptance criteria | Phase |
|---|---|---|---|---|
| ROLE-01 | Seed the 14 roles of §3.1 with the stated default permissions and default visibility | IAM | Fixture + effective-access test per role; System Admin has **no** business-data access by default; Security Admin business-content access is separate. | P2 |

### Authorization (§3.2–3.3)

| ID | Requirement | Module | Acceptance criteria | Phase |
|---|---|---|---|---|
| AZ-01 | RBAC combined with org, project/product, record and field rules | AZ | Policy engine evaluates role permissions ∩ scope grants ∩ record visibility ∩ field class. | P2 |
| AZ-02 | Immutable owning org on every customer-facing record | AZ, WI | DB: `tenant_id` NOT NULL for customer-originated types; update blocked by trigger; API ignores/rejects client-supplied tenant. | P2/P3 |
| AZ-03 | Server-side enforcement on every request | AZ | No view without a declared policy (CI check). | P2 |
| AZ-04 | Customers see only customer-visible comments, fields, files, links, events | AZ | Customer projection serializers; ISO tests per resource. | P3 |
| AZ-05 | Internal notes distinct/labelled; default internal | WI | `visibility` defaults to `INTERNAL` at model, API and UI layers. | P3 |
| AZ-06 | Same policy for search, autocomplete, dashboards, notifications, digests, exports, API, reports | AZ, RPT, NTF | Single `scope_queryset()` used by all; architecture test forbids raw unscoped queries in those modules. | P2→P7 |
| AZ-07 | Internal cross-customer access explicit, role-justified, auditable | AZ | Cross-tenant grants are explicit rows; use is logged for sensitive actions. | P2 |
| AZ-08 | Delegated staff assistance access with scope and expiry | AZ | Time-boxed `AccessGrant` with reason, approver, auto-expiry job, audit. | P2 |
| AZ-09 | Suspension, revocation, reset, MFA privileged, throttling, periodic access review | IAM | django-axes-style throttling; quarterly review campaign workflow (P7 report, P8 campaign). | P2/P8 |
| AZ-10 | Deny by default for missing/conflicting permissions | AZ | Conflicts resolve to deny; unit tests over permission matrix. | P2 |
| AZ-11 | Create/edit roles; assign module/action permissions | IAM | Admin UI; system roles locked, custom roles allowed. | P2 |
| AZ-12 | Map users to multiple orgs, projects, products, teams | IAM | Many-to-many scoped role assignments. Customer users belong to exactly one org by default (D-011). | P2 |
| AZ-13 | Separate create/read/edit/assign/approve/export/delete/administer/view-internal-note permissions | AZ | Permission codes enumerated in `security.md`. | P2 |
| AZ-14 | Elevated permission for bulk update/export, visibility change, deletion, audit-log access | AZ | Separate permission codes + step-up MFA re-auth for these. | P2/P5 |
| AZ-15 | Effective-access preview for admins | IAM | "Explain" endpoint returns grant chain for (user, action, resource). | P2 |

### Workflow and approvals (§5.1–5.4)

| ID | Requirement | Module | Acceptance criteria | Phase |
|---|---|---|---|---|
| WF-01 | Standard customer request workflow (10 steps of §5.1) seeded | WF | Seeded definition; E2E covers submit→close. | P4 |
| WF-02 | Defect workflow incl. alternates (Duplicate, Cannot Reproduce, Rejected, Deferred, Won't Fix, Reopened), configurable by defect type | WF | Seeded; transitions table-tested. | P4 |
| WF-03 | Change workflow + separate guarded emergency path with retrospective approval | WF, APR | See FR-CHG-05/06. | P4 |
| WF-04 | Transitions admin-configured and enforced server-side | WF | Guard evaluation only in `workflow_engine.services`; API/bulk/import all go through it. | P4 |
| WF-05 | Transition may specify allowed roles, preconditions, required fields, validators, notifications, side effects | WF | Declarative JSON schema; validators/actions from a registered allow-list (no arbitrary code/expressions). | P4 |
| WF-06 | Approval bound to record revision; material change can invalidate | APR | Decision.revision_id FK; stale detection test. | P4 |
| WF-07 | No self-approval where SoD enabled | APR | Requester, assignee-of-implementation and approver distinctness rules configurable. | P4 |
| WF-08 | Delegation with start/end, scope, audit | APR | Delegation rows; decisions record `on_behalf_of`. | P4 |
| WF-09 | Workflow changes never rewrite history; records keep provenance | WF | Definitions versioned & immutable once active; items pinned to version; migration of items between versions is an explicit audited job. | P4 |
| WF-10 | Automation rules: conditions, actions, retries, idempotency, execution log | WF | Rule executions logged with idempotency key. | P5 |

### Core business rules (§5.5)

| ID | Rule | Module | Acceptance criteria | Phase |
|---|---|---|---|---|
| BR-01 | Submission needs owning customer (customer-originated), type, title, description, reporter | WI | DB + service validation. | P3 |
| BR-02 | Every active record has a status; assigned work has an owner or explicit unassigned queue | WI | DB check constraint (assignee OR queue). | P3 |
| BR-03 | Priority and severity are distinct | WI | Separate fields; no implicit derivation (optional matrix later). | P3 |
| BR-04 | Closure needs resolution code + summary; selected types need verification/acceptance | WF | Transition guards. | P4 |
| BR-05 | Approved change links to impact assessment and decision evidence | APR | Guard on Approved. | P4 |
| BR-06 | Customer-visible issue still subject to field/attachment/link visibility | AZ | ISO test with a public issue containing internal children. | P3 |
| BR-07 | Deleting a parent never orphans history; soft delete default | WI | FK `PROTECT`; soft-delete cascade rules. | P3 |
| BR-08 | SLA uses configured calendar/timezone; UTC storage; display in user TZ | SLA, core | `USE_TZ=True`; tests across TZs. | P1/P5 |

### Notification events (§6.1)

| ID | Event | Acceptance criteria | Phase |
|---|---|---|---|
| NTF-01 | Request submitted → reporter + intake queue | Customer receipt hides internal assignment unless configured. | P3 |
| NTF-02 | Assignment/reassignment → assignee, prior assignee (cfg), queue lead | Link + concise summary. | P5 |
| NTF-03 | Clarification requested → reporter/designated contact | SLA pause per policy. | P5 |
| NTF-04 | Approval requested/decided → approver, requester (as permitted), owner | Decision timestamp captured. | P4 |
| NTF-05 | SLA warning/breach → assignee, lead, escalation list | Deduplicated; delivery logged. | P5 |
| NTF-06 | Public comment/status change → watchers, customer participants | Never internal-note content (AT-03). | P3 |
| NTF-07 | Resolution/acceptance → reporter, authorised approver | Customer-safe resolution + reopen action. | P5 |

### Integrations (§6.2) and API security (§6.3)

| ID | Requirement | Acceptance criteria | Phase |
|---|---|---|---|
| INT-01 | SMTP outbound, retry queue, delivery log; inbound email-to-ticket later | Outbound P3/P5; inbound R2 (P9). | P5 / P9 |
| INT-02 | IdP OIDC/SAML; group→role mapping cannot bypass tenant rules | Mapping only to roles within the org bound to the IdP connection. | P2/P6 |
| INT-03 | Git/CI links via webhook/API adapters | See FR-DEV-04. | P6 |
| INT-04 | Optional calendar feed, no SaaS | Per-user revocable iCal token; feed scoped to user's permissions. | P9 (R2) |
| INT-05 | BI on read-only reporting schema preserving access control | See RPT-06, D-014. | P7 |
| INT-06 | Versioned REST API for CRUD, workflow actions, search, links, reporting | `/api/v1/`; OpenAPI published. | P2→P7 |
| INT-07 | Webhooks: signed (HMAC-SHA256), retry, idempotency key, history, secret rotation | Dual-secret rotation window; payload minimal by default. | P6 |
| API-01 | Short-lived tokens or secure sessions; scoped service accounts | Session cookie for UI; hashed opaque PATs/service tokens with scopes + expiry. | P2 |
| API-02 | Same authz for UI, API, bulk, export, webhooks | Same service layer. | P2→ |
| API-03 | Validation, rate limits, sensitive-op logging, mass-assignment protection | Explicit serializer field allow-lists; read-only server-owned fields. | P2→ |
| API-04 | Publish OpenAPI, error model, pagination, filter syntax, deprecation policy | drf-spectacular; RFC 9457 problem+json. | P2 |
| API-05 | No confidential values in logs/webhook payloads unless authorised | Logging filter; webhook field allow-list per subscription. | P2/P6 |

### Search, dashboards, reporting (§7)

| ID | Requirement | Acceptance criteria | Phase |
|---|---|---|---|
| SRCH-01 | Full-text over authorised titles, descriptions, comments, attachment metadata (file content optional) | PostgreSQL FTS; comment index split by visibility. | P5 (basic) / P7 |
| SRCH-02 | Structured filters: customer, product, project, type, status, priority, severity, owner, reporter, tag, release, dates | Field registry. | P7 |
| SRCH-03 | AND/OR groups, saved private/shared queries, sort, paging, column selection | Query AST v1 schema. | P7 |
| SRCH-04 | Relative dates (last 7/30/90 d, due this week, overdue) | Evaluated in viewer's timezone. | P7 |
| SRCH-05 | Permission-aware autocomplete and counts; never reveal unauthorised records | ISO tests on counts/autocomplete. | P3/P7 |
| SRCH-06 | Export filtered results CSV/JSON with audit | = FR-DAT-01. | P7 |
| DSH-01 | Executive portfolio dashboard | P7 |
| DSH-02 | Customer portal dashboard (own org only) | P3 (basic) / P7 |
| DSH-03 | Support operations dashboard | P5 (basic) / P7 |
| DSH-04 | Requirements & change control dashboard | P7 |
| DSH-05 | Engineering delivery dashboard | P7 |
| DSH-06 | Defect quality dashboard | P7 |
| DSH-07 | Release readiness dashboard | P6 (basic) / P7 |
| DSH-08 | Customer account health dashboard | P7 |
| DSH-09 | Audit and access dashboard | P7 |
| RPT-01 | Interactive filters, drill-down to authorised records, sortable tables, trend charts | Drill-down reuses the same compiled query + extra predicate. | P7 |
| RPT-02 | CSV export; PDF optional via FOSS | CSV MVP; PDF via WeasyPrint (BSD-3) R2. | P7 / P9 |
| RPT-03 | Saved/shared report definitions; viewers' permissions apply | Sharing shares the definition, never the result set. | P7 |
| RPT-04 | Scheduled email reports only to approved recipients, only their data | Evaluated as recipient at send time (AT-15). | P7 |
| RPT-05 | Documented metric definitions | `reporting-metrics.md`, product-owner approved. | P5/P7 |
| RPT-06 | Read-only reporting schema / materialised views; no unrestricted BI production access | D-014. | P7 |
| RPT-07 | Small counts/dimensions must not expose other customers indirectly | Customer-facing aggregates computed over own tenant only; cross-tenant dims never offered to customer principals; k-threshold option for masked internal audiences. | P7 |

### Data principles (§8.2), privacy (§9.3), licensing (§10.2), topology & environments (§10.3–10.4)

| ID | Requirement | Phase |
|---|---|---|
| DM-01 | UUID primary keys + separate human-readable IDs | P1/P3 |
| DM-02 | UTC storage; preserve original event time + display TZ | P1 |
| DM-03 | tenant_id on tenant-owned data, enforced by service layer + DB constraints (+ RLS, D-005) | P2 |
| DM-04 | File bytes outside DB; metadata, checksum, owner, visibility, retention in DB | P3 |
| DM-05 | Soft deletion + retention; record anonymisation/deletion actions | P3/P8 |
| DM-06 | Migrations, indexes, referential integrity, backup/restore docs | P1→P8 |
| DM-07 | Auditable mapping of customer-visible status labels ↔ internal states | P4 |
| PRV-01 | Data minimisation; retention periods & lawful basis with privacy owner | P8 (D-018) |
| PRV-02 | Role-based masking in reports/exports; log high-risk access | P7 |
| PRV-03 | No full descriptions/confidential attachments/personal data in emails by default | P3 |
| PRV-04 | Access/correction/export/deletion workflows where required | P8 |
| PRV-05 | Data inventory, data-flow diagram, dependency register, incident response procedure | P0 draft / P8 |
| PRV-06 | Explicit statement that the system does not guarantee compliance | P8 docs |
| LIC-01 | No mandatory paid licence/subscription/hosted API/commercial plugin/proprietary runtime | P0→ (CI gate) |
| LIC-02 | OSI licences per org policy; record licence, version, source, transitive deps, notices | P0/P1 |
| LIC-03 | Prefer permissive licence for own code | P0 (D-002) |
| LIC-04 | Review GPL/AGPL obligations for distribution/network service | P0 (D-001/D-003) |
| LIC-05 | SBOM (CycloneDX/SPDX), notices, vuln report, reproducible build per release | P1 |
| LIC-06 | Verify edition boundaries at the selected version | P0/P1 |
| LIC-07 | FOSS fonts, icons, datasets, doc tooling, CI deps | P0/P1 |
| TOP-01 | Proxy → stateless app → PostgreSQL; worker + scheduler; private file store; SMTP; monitoring; backups; DB/files never public | P1 |
| ENV-01 | Dev: synthetic data only, no prod credentials | P1 |
| ENV-02 | CI: tests, lint, dep/licence scan, security checks, migration validation, artefacts | P1 |
| ENV-03 | Staging: prod-like config, anonymised data, UAT, upgrade rehearsal | P8 |
| ENV-04 | Production: approved release, pre-migration backup, checklist, health checks, rollback | P8 |

### Master-Prompt-only constraints

| ID | Constraint | Phase |
|---|---|---|
| MP-01 | Runs fully offline except explicitly configured outbound integrations (no CDN fonts, no telemetry, no external calls in core) | P1 (CI check: build with network off) |
| MP-02 | No hard-coded secrets, tenant/customer IDs or production data in code, tests, logs, examples | P1 |
| MP-03 | Licence register + SBOM covering transitive deps, images, fonts, icons, test & build tools | P1 |
| MP-04 | Customer-visible projections/serializers defined separately from staff representations | P3 |
| MP-05 | Permission filtering before pagination, counts, aggregation, export | P2→P7 |
| MP-06 | Least-privilege service accounts; scoped API tokens with revocation, expiry, rotation | P2 |
| MP-07 | Idempotent, retry-safe background jobs with durable state | P1/P5 |
| MP-08 | Consistent error responses with correlation IDs | P1 |
| MP-09 | No existence leaks via errors, counts, IDs, recipients, file URLs, timing | P2→P8 |
| MP-10 | Administrators cannot silently rewrite historical decisions | P4 |
| MP-11 | Audit visibility changes, permission changes, denied high-risk access | P2 |
| MP-12 | Negative security tests for every major data-access path | P2→P8 |
| MP-13 | Modular monolith, no circular module deps (enforced by import-linter, BSD-2) | P1 |
| MP-14 | Loading/empty/error/permission-denied/success states in UI | P3→ |
| MP-15 | Separate customer and internal UI experiences; internal modules not exposed to customers | P1 (D-016) |

## 4. Acceptance tests (§11) → requirements

| AT | Scenario | Proves | Phase where it first passes |
|---|---|---|---|
| AT-01 | Cross-tenant open by URL/API id → denied, no existence leak, logged | NFR-SEC-01, AZ-02/03, MP-09 | P2 (synthetic resource) / P3 (work items) |
| AT-02 | Customer search/export/download return only own data | FR-PORT-09, FR-DAT-01, SRCH-05 | P3 / P7 |
| AT-03 | Internal note invisible in portal, API, email, export, notification | AZ-04/05, FR-WI-04, NTF-06 | P3 (email P5, export P7) |
| AT-04 | Customer submits change request → ID, validation, audit, confirmation | FR-PORT-02/04, FR-AUD-01 | P3 |
| AT-05 | Unapproved change → implementation blocked unless emergency path | FR-CHG-05 | P4 |
| AT-06 | Material edit after approval → re-approval | FR-CHG-07, WF-06 | P4 |
| AT-07 | SLA warning/breach once per rule; calendar & pauses respected | FR-SUP-03/04/05 | P5 |
| AT-08 | Failed test retained; defect link; release gate blocks | FR-QA-02/03/05 | P6 |
| AT-09 | Customer release notes contain only approved customer-visible content | FR-REL-06 | P6 |
| AT-10 | Cross-project report only includes granted scope; drill-down same scope | AZ-06, RPT-01 | P7 |
| AT-11 | Import with invalid/duplicate rows → dry-run errors, no partial mutation | FR-DAT-02 | P8 |
| AT-12 | Restore into isolated env within RPO/RTO; integrity checks pass | NFR-BCP-01 | P8 |
| AT-13 | Suspended user's active session/token revoked within window | FR-IAM-03/04 | P2 |
| AT-14 | New dependency → licence & vuln scan, SBOM & notices updated | NFR-SEC-09, LIC-05 | P1 |
| AT-15 | Scheduled report to customer approver contains only their scope; audited | RPT-04 | P7 |

## 5. Known gaps in the scope baseline (feed into decisions log)

See `decisions-log.md` (D-xxx) for proposed resolutions. The ones that affect rows above:

* **No Contract/Service Agreement entity** in §8.1, although FR-SUP-03 and FR-CHG-03 key on "contract tier": added as `ServiceAgreement` (D-012).
* **Release/Test as work-item types vs separate entities** (§4.3 vs §8.1): resolved by D-008.
* **"Immutable owning org" vs mis-filed records**: resolved by D-009.
* **Cross-tenant links/duplicates**: resolved by D-010.
* **Risk type** is in FR-WI-01 but missing from Appendix A request types; it is seeded anyway.
* **Phase ordering** differs between scope §12.1 and the Master Prompt: Master Prompt gates adopted, mapping in `phase-plan.md`.
