# CSLMS — Security and Penetration-Test Preparation Pack

_Release 1.0.0-rc1 + Phases 5, 6 and 8 · 21 Nov 2026_

This pack gives an external penetration tester, or a customer's security reviewer, what they need to plan a test: scope, architecture, the controls to try to break, test accounts, and the results of our own testing. Report findings to the vendor's security contact; do not test production without a signed rules-of-engagement.

## 1. Scope

| In scope | Address (test environment) | Notes |
|---|---|---|
| Customer portal (SPA) | `/portal/` | Customer users and customer administrators |
| Staff workspace (SPA) | `/workspace/` | All staff roles, administration console |
| REST API | `/api/v1/…` | OpenAPI at `/api/v1/openapi.json` (disabled in production) |
| SCIM 2.0 | `/scim/v2/…` | Per-organisation bearer tokens |
| SSO endpoints | `/api/v1/auth/sso/*`, `/api/v1/auth/saml/*` | OIDC and SAML 2.0 |
| Inbound SCM webhooks | `/api/v1/integrations/scm/{repo}` | HMAC-signed (GitHub, GitLab, Gitea) |

Out of scope: denial-of-service and volumetric testing, the hosting provider's infrastructure, third-party identity providers, social engineering.

## 2. Architecture in one paragraph

nginx serves both single-page apps and proxies `/api/`, `/scim/` and `/healthz/` to a FastAPI application (Python 3.12) backed by PostgreSQL 16, with Valkey for rate limiting and a background worker for audit sealing, notifications, webhooks, SLA timers and data retention. Every request runs inside a database transaction bound to the caller's identity; PostgreSQL row-level security enforces tenant isolation independently of the application code. The application role cannot bypass RLS; schema changes run under a separate owner role.

## 3. Controls to try to break

| Area | Control | Where to probe |
|---|---|---|
| Tenant isolation | Three walls: data model (composite keys), application scoping (uniform 404), PostgreSQL RLS on all tenant tables | Cross-tenant IDs and keys in every endpoint; search facets; exports; SCIM tokens of another organisation |
| Authentication | Argon2id passwords, lockout, TOTP MFA, 15-minute JWT access tokens, rotating HttpOnly SameSite=Strict refresh cookie with reuse detection | Token replay, refresh-token theft, MFA bypass, lockout bypass via SSO |
| Single sign-on | OIDC: PKCE (S256), state and nonce, exact issuer, audience/azp, asymmetric algorithms only, JWKS key rotation. SAML: signature verified with the configured certificate and only the verified XML is read; InResponseTo, audience, recipient, destination, time windows; hardened XML parser | ID-token forgery, `alg` confusion, nonce/state replay, SAML signature wrapping, XXE, assertion replay, account linking to another organisation |
| Provisioning (SCIM) | Token scoped to one organisation; removal deactivates; System Administrator cannot be granted by a directory | Cross-organisation users or groups, privilege escalation via Groups, filter injection |
| Authorisation | Default-deny permission checks; workflow guards (CCB approval, linked pull request, independent QA evidence, release membership); separation of duties | Moving items through forbidden transitions, bulk actions bypassing guards, self-verification |
| Customer data boundary | Internal notes, internal attachments, time logs and labels never reach customers (API projection and RLS) | Portal API, notifications, e-mails, webhooks and chat messages for customer-scoped channels |
| Audit | Append-only table with a sealed hash chain; administrators cannot read it, auditors cannot change anything | Tampering, deletion, reading without `audit.read` |
| Privacy | Signed data-subject export; erasure anonymises identifiers but never rewrites the audit chain; legal hold | Export of another person's data, erasure bypassing legal hold |
| Outbound requests | Webhooks and identity-provider calls: https only, no private or loopback targets (SSRF), no redirects; chat URLs limited to Slack and Microsoft hosts and stored encrypted | SSRF through webhook, issuer, JWKS or SAML URLs |
| Uploads | 25 MB limit; content sniffing with extension allow-list; optional ClamAV | Polyglot files, renamed executables, zip bombs, path traversal in names |
| Imports | 10 MB / 5,000 rows; CSV formula characters neutralised on export; dry run writes nothing | CSV injection, oversized input, cross-project import |
| Browser | Strict CSP (no inline script), COOP/COEP/CORP, frame-ancestors none, no tokens in web storage | XSS via Markdown in comments and descriptions (raw HTML is never rendered; only https and mailto links) |

## 4. Test accounts (test environment only)

Ask the vendor to create a dedicated test tenant. The demo data set provides one account per role (`admin@`, `agent@`, `lead@`, `eng@`, `dev@`, `qa@`, `ccb@`, `director@`, `rel@`, `arch@`, `audit@demo.example.com`; customers `alice@`, `andy@demo.example.com`, `bob@globex.example.com`). Passwords are issued separately and are never written in documents.

## 5. Our own testing (21 Nov 2026)

| Test | Result |
|---|---|
| Automated test suite | 124 backend tests (incl. cross-tenant isolation, RLS bypass attempts, SSO/SAML attack cases, SCIM isolation, privacy) and 16 frontend tests (incl. Markdown injection) — all pass |
| OWASP ZAP baseline | Portal and workspace: **0 failures, 65 passes**; 3 informational warnings each (comments in bundled JavaScript, cacheable hashed assets, "modern web application"). Reports: `zap-baseline-portal.html`, `zap-baseline-workspace.html` |
| Dependency audit | `pip-audit`: no known vulnerabilities; `npm audit`: 0 vulnerabilities |
| Load (single laptop) | 5,500 human-paced users, 0 errors; see `07-release-readiness.md` §4 for the honest limits |
| Backup | Off-host copy and checksum-verified retrieval rehearsed; restore drill RTO 13–21 s on demo data |

## 6. Known limitations to note in a report (not defects)

* **Audit entries are retained after erasure** (pseudonymous), by design and documented as F-21.
* **SAML encrypted assertions are not supported**; providers must send signed, unencrypted assertions over TLS.
* **Imported historic items** carry the status from the source system, set by an audited import step instead of the live workflow gates.
* **Principal loading per request**: deactivation takes effect on the very next request; there is no session cache to poison, at a throughput cost (see `07-release-readiness.md`).
