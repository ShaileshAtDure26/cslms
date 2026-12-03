# CSLMS — Threat Model (Phase 0 draft)

Method: STRIDE per trust boundary, plus an abuse-case catalogue. Reference standard: OWASP ASVS 5.0 Level 2 (Level 3 controls for tenant isolation and audit). This draft is reviewed again at the P4, P7 and P8 gates.

## 1. Assets (ranked)

| # | Asset | Why it matters |
|---|---|---|
| A1 | Customer business content: requests, descriptions, attachments | Confidential to each tenant. A cross-tenant leak is the top business risk. |
| A2 | Internal notes, technical resolutions, impact assessments, cost/effort | Never customer-visible. May reference other customers. |
| A3 | Approval decisions and audit trail | Integrity is legally and operationally relied on. |
| A4 | Credentials, sessions, API tokens, webhook secrets, IdP config | Lead to everything else. |
| A5 | Authorization configuration (roles, grants, field visibility) | Changing it silently = privilege escalation. |
| A6 | Personal data of contacts/users | Privacy obligations. |
| A7 | Backups and exports | Bulk copies of A1–A6. |
| A8 | Availability of SLA timers and notifications | Contractual SLAs. |

## 2. Actors

Anonymous internet user · Customer user (benign or malicious, incl. a malicious user in tenant A) · Compromised customer account · Internal staff with limited scope · Malicious or curious insider · System administrator (technical, not business) · Integration/service account · Compromised Git/CI system sending webhooks · Malicious file uploader · BI user · Attacker with stolen backup.

## 3. Trust boundaries

TB1 Internet ↔ Nginx · TB2 Nginx ↔ app · TB3 app ↔ PostgreSQL/Valkey/file store · TB4 app → SMTP / outbound webhooks / IdP · TB5 inbound webhooks → app · TB6 reporting DB ↔ BI · TB7 operator ↔ host/backups · TB8 customer bundle ↔ staff bundle (information-disclosure boundary only).

## 4. STRIDE summary

| Boundary / component | S | T | R | I | D | E | Key mitigations |
|---|---|---|---|---|---|---|---|
| TB1 login & session | Credential stuffing, phishing | – | – | User enumeration via reset/login | Login floods | Session fixation | Argon2id, throttling (IP + account), uniform responses, MFA for staff, session rotation on login/privilege change, Secure/HttpOnly/SameSite=Lax cookies, HSTS |
| TB2 REST API | Token theft | Mass assignment, parameter tampering | Missing audit | **IDOR/BOLA**, verbose errors, count leaks | Expensive queries | Role/permission escalation via API | Central policy, scoped querysets, allow-list serializers, uniform 404, problem+json without internals, rate limits, query guards, step-up for high-risk ops |
| Query builder / reporting | – | – | Export without trace | **Aggregate and drill-down leaks**, field leaks via filter/sort on hidden fields, timing | Heavy GROUP BY | – | Registry per principal, scope before aggregate, hidden field = unknown field, statement_timeout, async exports, audit |
| Search / autocomplete | – | – | – | Matching on hidden text, suggesting other tenants' users/items | – | – | Visibility-split indexes, same-SQL scoping, autocomplete limited to scope |
| Notifications | Spoofed sender | Template injection | – | **Internal content or other-tenant recipients in email**, link tokens | Storms | – | Recipient resolution through policy per recipient, customer-safe templates, autoescape, no tokens in links, dedupe/rate caps, SPF/DKIM guidance |
| Attachments | – | Malicious file replaces content | – | Guessable URLs, internal files to customers | Zip bombs, huge uploads | Stored XSS via HTML/SVG | Random keys, authorised X-Accel delivery, `PENDING_SCAN`, size/type limits, attachment-only disposition, nosniff, CSP |
| Workflow / approvals | Approving as someone else | Approving stale revision, editing after approval, backdating | Denying a decision | – | – | Self-approval, emergency path abuse | Revision-bound decisions, SoD rules, immutable decisions, emergency permission + mandatory retrospective, audit |
| Admin / config | – | Silent workflow/history rewrite, visibility flip to public | – | – | – | Admin grants self business access | Immutable workflow versions, audited visibility change with step-up, System Admin ≠ business access, two-person rule for hard delete (D-021) |
| Audit | – | **Tamper/delete events** | – | Audit view leaks other tenants | – | – | INSERT-only role, triggers, hash chain + external anchor, scoped audit views |
| TB3 data stores | – | Direct DB writes | – | Network exposure of DB/Valkey | – | App role with excess rights | Private network, no published ports, least-privilege DB roles, RLS, Valkey ACL/password, TLS option |
| TB4 outbound webhooks | – | – | – | Payload over-sharing | – | **SSRF** to internal services | Destination allowlist, block private/link-local ranges, no redirects, timeouts, minimal payloads |
| TB5 inbound webhooks | Forged CI events | Replay | – | Probing for item keys | Flood | – | HMAC + timestamp, replay window, per-source secret, ignore unknown keys silently, rate limit |
| TB6 BI | – | – | – | Unrestricted table access | Long queries on primary | – | Reporting schema only, RLS role, replica, timeouts |
| TB7 backups | – | – | – | Stolen backup | – | – | Encrypted backups, separate keys, off-host, restore drills |
| Supply chain | Typosquat package | Malicious update | – | – | – | Build compromise | Lockfiles with hashes, pip-audit, npm audit, SBOM, licence gate, pinned base image digests, review of new deps |

## 5. Abuse-case catalogue (each becomes ≥1 negative test)

| ID | Abuse case | Expected control | Test suite |
|---|---|---|---|
| AB-01 | Tenant A user changes `/work-items/{uuid}` to tenant B's UUID | 404, identical to non-existent; security event logged | ISO, AT-01 |
| AB-02 | Tenant A submits `tenant_id`/`organization` of B in create/update payload | Field ignored/rejected; record created in A | ISO |
| AB-03 | Customer reads internal note via API include/expand params, timeline, revision history or webhook | Never present in customer projections | ISO, AT-03 |
| AB-04 | Customer filters/sorts by an internal field (e.g. `internal_resolution contains "X"`) to infer content | Field unknown to registry for customer → validation error identical to typo | R |
| AB-05 | Customer infers other tenants via count badges, "N results", pagination totals, ID gaps | Counts post-scope; per-tenant display keys (ADR-0017) | ISO, R |
| AB-06 | Autocomplete for @mention/assignee reveals staff or users of other tenants | Customer autocomplete limited to own org + explicitly customer-visible staff contacts | ISO |
| AB-07 | Customer guesses or reuses attachment download URL from another tenant or after access revoked | Policy check on every download; no static URLs | ISO, AT-02 |
| AB-08 | Uploading HTML/SVG with script; polyglot files; zip bomb | Type allowlist, attachment disposition, CSP, size limits, scan | A |
| AB-09 | Linked-record preview shows title of other tenant's duplicate/parent | Link previews filtered per viewer; cross-tenant links only via internal items | ISO |
| AB-10 | Release notes include an item title from another customer | Notes generated per tenant from that tenant's visible items + public items | ISO, AT-09 |
| AB-11 | Scheduled report recipient lost access since scheduling | Evaluated at send time as recipient; skip + notify owner | R, AT-15 |
| AB-12 | Report shared to a role whose members have narrower scope | Shared definition, viewer's own scope applies | R, AT-10 |
| AB-13 | Requester approves own change (or via delegate who is themselves) | SoD rule blocks | U, A |
| AB-14 | Approver approves revision N; requester edits material field; implementation proceeds | Decision stale; transition guard blocks | U, AT-06 |
| AB-15 | Staff invokes emergency path without permission or to bypass routine approval | Separate permission; justification; retrospective task; reported in dashboard | A |
| AB-16 | Admin edits active workflow to drop history or re-label past decisions | Active versions immutable; history tables append-only | U |
| AB-17 | Admin deletes or edits audit rows via DB as app role | Permission denied; chain verification fails if done as owner | I |
| AB-18 | System Admin grants self a business role silently | Role grants audited, security-event alert, optional two-person approval for privileged grants | A |
| AB-19 | Suspended user continues with existing session/token | Session registry purge; token revocation check per request | AT-13 |
| AB-20 | Credential stuffing / password-reset enumeration | Throttle, uniform responses and timing, MFA | A |
| AB-21 | CSRF on state-changing endpoints from malicious site | Django CSRF + SameSite; API tokens never accepted via cookie | A |
| AB-22 | Stored XSS in rich text/comments/KB → steals staff session | Markdown → sanitised HTML (nh3), CSP nonces, React escaping, no `dangerouslySetInnerHTML` without sanitiser | A, E2E |
| AB-23 | SSRF via webhook URL, IdP metadata URL, avatar URL | Allowlist, private-range block, admin-only config, no fetch of user URLs | A |
| AB-24 | Forged/replayed inbound CI webhook transitions an item | Signature + timestamp; inbound events can only add links/deployment records unless mapped to an allowed transition for a service account | A |
| AB-25 | Export of large dataset by compromised staff account | Export permission + step-up MFA + rate limit + audit + alert on volume threshold | A |
| AB-26 | Bulk transition includes items outside actor's scope | Per-item authorisation; preview shows only permitted; out-of-scope silently excluded and counted as "not permitted" without IDs | ISO |
| AB-27 | Import file targets another tenant via org column | Org column resolved against importer's grants; rejected rows reported | ISO, AT-11 |
| AB-28 | Notification to watcher who lost access | Recipient set re-evaluated at send time | I |
| AB-29 | Email reply/forward exposes confidential content | Default templates contain no description/body | U |
| AB-30 | CSV formula injection in export opened by staff | Prefix neutralisation | U |
| AB-31 | Timing difference between "exists but forbidden" and "missing" | Same code path and query shape; P8 timing test with tolerance | P |
| AB-32 | Webhook subscription created by tenant admin receives other tenants' events | Subscription scope bound to creator's grants; events filtered per subscription principal | ISO |
| AB-33 | BI user queries production tables | BI role has no grants outside reporting schema | I |
| AB-34 | Backup theft | Encryption at rest with separate key custody | OPS |
| AB-35 | Malicious dependency/licence change in update | Lockfile hashes, licence gate, SBOM diff review | CI, AT-14 |
| AB-36 | Delegated-assistance grant left open indefinitely | Mandatory expiry, auto-revoke job, report of active grants | U |
| AB-37 | Error message leaks SQL, stack trace or object existence | DEBUG off in prod (startup check), generic problem+json | A |
| AB-38 | Valkey exposed without auth → task injection (pickle) | JSON serializer only (no pickle), ACL/password, private network | I |

## 6. Security defaults chosen where scope was ambiguous (safer option)

* MFA mandatory for **all staff**, not only "privileged" (D-020).
* Customer-visible statuses use a mapped label; internal state names never leak (DM-07).
* "Impacted customers" on changes is internal-only.
* Email bodies exclude descriptions and comment text by default (PRV-03). Opt-in per template, never for internal content.
* Celery uses the JSON serializer; pickle is disabled.
* `DEBUG`, `ALLOWED_HOSTS='*'`, default `SECRET_KEY` and missing TLS settings cause startup failure in production mode.
* Delegated assistance grants max 30 days, default 72 h.

## 7. Residual risks / to revisit

Side-channel timing (AB-31) can be reduced, not eliminated. RLS policy complexity needs dedicated SQL tests. SAML library maintenance cadence. Insider with DB owner credentials (mitigated by hash-chain anchors and operational separation, not prevented).
