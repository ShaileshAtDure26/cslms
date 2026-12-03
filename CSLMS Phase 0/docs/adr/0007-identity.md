# ADR-0007 Identity and authentication
**Status:** Proposed
## Decision
* **django-allauth** 65.x (MIT) for local accounts, email verification, password reset, MFA (TOTP, recovery codes, WebAuthn) and the OIDC and SAML providers. One library covers FR-IAM-01/03/04. The SAML provider relies on python3-saml/xmlsec. Its maintenance cadence is low (python3-saml last released Oct 2023), so it is flagged in the risk register.
* Password hashing: Argon2id (argon2-cffi, MIT) as the primary hasher. Offline breached-password check against a bundled list (no external API).
* Brute-force throttling: django-axes (MIT) or our own Valkey limiter (decided in P2).
* Sessions: DB-backed, linked to a `user_session` registry table, so suspension and "revoke all" delete server-side state immediately (AT-13 window = next request).
* **Keycloak** (Apache-2.0) is an *optional* external IdP for organisations wanting central SSO/MFA/LDAP. Never required. Tested in CI with a Keycloak container.
* IdP group → role mapping is bound to an IdP connection that is itself bound to one organisation (customer IdP) or to staff. A mapping can never produce a grant outside that binding (INT-02).
* MFA: mandatory for all **internal staff** accounts (safer than "privileged only", D-020). Enforceable per customer org. Mandatory for customer org admins by default.
