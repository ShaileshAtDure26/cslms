# Architecture Decision Records

Format: Context → Decision → Consequences → Alternatives. Status values: Proposed, Accepted, Superseded. **All ADRs are Proposed until approved at the Phase 0 gate.**

| ADR | Title | Status | Linked decision |
|---|---|---|---|
| 0001 | Modular monolith | Proposed | – |
| 0002 | Backend: Python, Django, DRF | Proposed | D-017 |
| 0003 | PostgreSQL as system of record, search and reporting base | Proposed | D-017 |
| 0004 | Background jobs: Celery + Valkey + transactional outbox | Proposed | D-006 |
| 0005 | Tenant isolation: shared schema, policy layer, PostgreSQL RLS | Proposed | D-004, D-005 |
| 0006 | Authorization model: RBAC × scoped grants × visibility classes | Proposed | D-011 |
| 0007 | Identity: django-allauth local+MFA+OIDC/SAML; Keycloak optional | Proposed | D-020 |
| 0008 | Frontend: React/TS with separate portal and workspace bundles | Proposed | D-016 |
| 0009 | Search on PostgreSQL FTS + pg_trgm | Proposed | – |
| 0010 | Reporting: AST query builder, reporting schema, recipient-evaluated schedules | Proposed | D-014 |
| 0011 | File storage and malware scanning | Proposed | – |
| 0012 | In-house metadata-driven workflow engine | Proposed | – |
| 0013 | Append-only audit with DB enforcement and hash chain | Proposed | – |
| 0014 | Packaging and deployment: OCI + Compose, Nginx, systemd option | Proposed | D-019 |
| 0015 | Observability with application-native + optional Prometheus | Proposed | – |
| 0016 | Project's own license | Proposed | D-002 |
| 0017 | Human-readable IDs that do not leak cross-tenant volume | Proposed | D-007 |
| 0018 | API style, errors, pagination, tokens | Proposed | – |
