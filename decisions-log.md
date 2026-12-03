# CSLMS — Decisions Log & Unresolved Decisions

Every entry is **Proposed** until the sponsor, product owner or security owner records an approval. **Blocking** means Phase 1 cannot sensibly start without an answer. Every other entry proceeds on the recommended default unless overridden, and the default is recorded as the decision.

## A. Blocking decisions (needed before Phase 1)

### D-001 Operating and distribution model — BLOCKING
| Option | Consequence |
|---|---|
| **A. You operate one multi-tenant deployment for many customers (recommended interpretation of §2.3)** | Full tenant isolation design applies. AGPL network-use obligations matter only for optional AGPL services, which you run unmodified. |
| B. You ship CSLMS to customers who each self-host (single- or few-tenant) | Packaging/upgrade tooling, offline installer and own-code licence (D-002) become central. Multi-tenancy is still built but mostly dormant. |
| C. Both | Design for A, package for B. ~10–15% more effort in P1 and P8 (installer, upgrade testing across versions). |

**Recommendation:** C if any customer may ever host it, otherwise A. The architecture is the same; only packaging and support effort differ.

### D-003 Licence acceptance policy — BLOCKING
Approve the class table in `license-register.md` §1. The point that actually matters: **LGPL-3.0 must be accepted** for `psycopg`, the only mature PostgreSQL driver for Django, used unmodified. Also needs approval: GPL/AGPL tools allowed **only** as optional, unmodified, separate services (ClamAV, Grafana, Garage) and CI-only tools.
**Recommendation:** approve as drafted.

### D-005 Database Row-Level Security as a second isolation wall — BLOCKING
| Option | Isolation | Cost |
|---|---|---|
| **A. App policy layer + PostgreSQL RLS (recommended)** | A policy bug does not become a customer-visible cross-tenant leak | ~1 extra week across P2, per-transaction `SET LOCAL`, SQL-level policy tests, pooler must be transaction-mode |
| B. App policy layer only | Single wall; relies entirely on code review and tests | Cheapest |
| C. Separate DB per tenant | Strongest | Breaks cross-customer staff views and reporting; heavy ops. Better offered as a separate deployment (D-004) |

### D-026 MVP boundary — BLOCKING (scope baseline)
**Recommendation:** MVP = all *Must* requirements plus the *Should* items marked MVP in the traceability matrix, delivered through P1–P8. R2 (P9) = FR-WI-06 merge, FR-REQ-06 baselines, FR-DEV-03 time tracking, FR-DEV-06 WIP limits, FR-ADM-05 sandbox promotion, INT-01 inbound email, INT-04 calendar feed, RPT-02 PDF, attachment content indexing. Nothing is removed from the matrix.

## B. Decisions with recommended defaults (proceed unless you object)

| ID | Topic | Recommended default | Impacted |
|---|---|---|---|
| D-002 | Own-code licence | **Apache-2.0**. No LICENSE file until approved. | ADR-0016 |
| D-004 | Contractual isolation for high-sensitivity customers | Offer a *dedicated deployment* (same product, own DB/stack) rather than in-app DB-per-tenant | ADR-0005 |
| D-006 | Job queue | Celery 5.6 + Valkey 9 + PostgreSQL outbox. Procrastinate (MIT) as fallback if you prefer one fewer component. | ADR-0004 |
| D-007 | Display IDs | Per-tenant counters with org short code: `ACME-CR-00042`. Internal: `TASK-01234`. Year segment optional. **Differs from the scope example, to prevent cross-tenant volume leakage.** | ADR-0017, FR-PORT-04 |
| D-008 | Release / Test Case / Risk / Task modelling | Rows in `work_item` (shared comments/links/audit/workflow) **plus** 1:1 extension tables. Test runs, results, deployments and environments are separate entities. | data-model |
| D-009 | Mis-filed record (wrong customer) vs immutable tenant | No in-place change. A privileged "re-home" creates a copy in the correct tenant, tombstones the original with a redirect for staff only, and audits both. Customer of the wrong tenant loses access immediately. | AZ-02 |
| D-010 | Same request from several customers / cross-tenant duplicates | Never merge or link tenant records directly across tenants. Link each to a shared **internal** parent (e.g. internal Requirement). Customers see only their own record and its customer-safe status. | FR-WI-05/06 |
| D-011 | Customer user in multiple orgs (e.g. a consultant) | One home org per customer account. Multiple orgs = separate accounts (or a future, explicitly designed multi-org switch). | AZ-12 |
| D-012 | Contract tier (not in scope data model) | Add `service_agreement` (tier, calendar, SLA policy set, approval overrides, validity). No billing data. | FR-SUP-03, FR-CHG-03 |
| D-013 | Audit tamper evidence | INSERT-only role + triggers + hash chain + daily anchor exported with backups | ADR-0013 |
| D-014 | BI access | Superset optional, connecting only to the reporting schema with an RLS-bound role. Initially restricted to internal global-scope analysts. Customers never get BI access. | ADR-0010 |
| D-016 | Separate customer/staff frontend bundles | Yes (portal + workspace builds) | ADR-0008 |
| D-017 | Versions | Python 3.13, Django 6.1 → **6.2 LTS before go-live**, PostgreSQL 18, Valkey 9, Node 24 LTS (build only), React 19. Alternative: Django 5.2 LTS (EOL Apr 2028). | ADR-0002/3 |
| D-019 | Non-container install | Documented systemd install on Debian 13. Smoke-tested in CI. Compose is the primary supported path. | ADR-0014 |
| D-020 | MFA scope | Mandatory for **all staff** and customer org admins. Optional/enforceable per customer org for other customer users. | FR-IAM-04 |
| D-021 | Dual control | Two-person approval for permanent deletion, retention purge and GLOBAL role grants. Delegated assistance grants: internal approver required; customer-org-admin consent configurable per org (default **off**). | AZ-08, AZ-14 |
| D-022 | Small-count suppression | k = 5 for masked internal audiences. Customer aggregates are own-tenant only, so no suppression needed there. | RPT-07 |
| D-024 | Inbound email-to-ticket | R2 (P9). Outbound only in MVP. | INT-01 |
| D-025 | Phase ordering | Follow the Master Prompt's 8 gated phases. Mapping to scope §12.1 in `phase-plan.md`. | – |
| D-027 | Customer approval semantics | A "customer approver of owning org" step type inside approval policies. Customer approval never replaces required internal approvals unless the policy says so. | FR-PORT-07 |
| D-028 | Rich text format | Markdown, rendered server-side with nh3 sanitisation. No raw HTML input. | AB-22 |
| D-029 | Customer-specific IdPs | Allowed. Each IdP connection is bound to one org. Its group mappings can only grant that org's customer roles. | INT-02 |
| D-030 | Language | English first. All UI strings externalised from P1. | NFR-LOC-01 |
| D-031 | Rich-text email | Plain text + minimal HTML templates. Content excluded by default (PRV-03). | FR-COM-02 |
| D-032 | Customer-visible staff identity | Show assigned support contact's display name only when the org setting allows (FR-PORT-05). Default: team name. | FR-PORT-05 |

## C. Planning inputs to confirm (assumptions until confirmed; not promises)

| ID | Item | Planning assumption |
|---|---|---|
| D-015 | Scale | 50 customer orgs, 2,000 named users (300 staff), **500 concurrent sessions**, 250k work items, 2M comments, 500 GB attachments over 3 years, 10 MB default / 100 MB max per file |
| D-018 | Privacy & retention | Source IP retained 90 days in security events, 1 year in audit. Work items retained while the contract is active + 7 years. Notifications 1 year. Audit 7 years. Exports auto-expire after 7 days. Owner: privacy owner. |
| D-023 | Availability & recovery | 99.5% monthly. RPO 24 h (PITR via WAL archiving will in practice give minutes). RTO 8 h. Weekly maintenance window. Business-hours support. |
| D-033 | Team | Assumed 1–2 developers plus Claude-assisted development. Durations in `phase-plan.md` scale with this. |

## D. Decision record template
```
D-xxx | Date | Decision | Options considered | Chosen | Approver | Consequences | Revisit trigger
```
