# CSLMS — Risk Register (Phase 0)

Scale: Likelihood (L) and Impact (I) 1–5. Score = L×I. Owner is the default proposal.

| ID | Risk | L | I | Score | Mitigation | Owner | Trigger / indicator |
|---|---|---|---|---|---|---|---|
| R-01 | Cross-customer data leakage through a less-obvious channel (aggregate, notification, link preview, search, export) | 3 | 5 | 15 | Three-wall isolation (ADR-0005), channel checklist, ISO tests mandatory per endpoint, reporting leak tests, P8 security review | Security owner | Any ISO test gap flagged by CI |
| R-02 | Scope creep from "all advanced features" | 4 | 4 | 16 | MVP boundary (D-026), phase gates, change control on this baseline | Product owner | Unplanned items entering a phase |
| R-03 | Workflow/config engine grows too complex to maintain or test | 3 | 4 | 12 | Registered building blocks only, no expression language, definition validator, table-driven tests per seeded workflow | Lead engineer | New block requests per phase > 5 |
| R-04 | FOSS dependency changes licence or edition (precedents: Redis 2024, MinIO 2025, Elasticsearch 2021) | 3 | 3 | 9 | Pinned versions, licence gate in CI, register, alternatives pre-identified (Valkey/Procrastinate, SeaweedFS/Garage) | Engineering | Upstream licence change notice |
| R-05 | Reporting load slows transactional system | 3 | 3 | 9 | statement_timeout, async exports, reporting schema → replica, indexes from field registry, P8 load tests | Engineering | p95 regression in CI perf smoke |
| R-06 | Email/queue outage loses notifications or escalations | 2 | 4 | 8 | Outbox in PostgreSQL, sweeper, retries, dead-letter, ops alerts | Operations | Outbox lag metric |
| R-07 | No reliable restore process | 2 | 5 | 10 | pgBackRest + restic, scripted restore drill in P8 and quarterly | Operations | Drill overdue |
| R-08 | Low customer adoption / portal confusion | 3 | 3 | 9 | Pilot after P5, usability sessions, simple forms, KB suggestions | Product owner | Email bypass rate |
| R-09 | SAML stack maintenance (python3-saml last release 2023; libxmlsec1 native dep) | 3 | 3 | 9 | OIDC first. SAML via Keycloak brokering as alternative (Keycloak speaks SAML to the IdP, OIDC to CSLMS). Monitor CVEs. | Security owner | CVE in xmlsec/python3-saml |
| R-10 | Lightly maintained frontend libs (e.g. @dnd-kit last publish 2024-12) | 2 | 2 | 4 | Wrap behind own components; alternatives (pragmatic-drag-and-drop, Apache-2.0) | Frontend | No release in 18 months |
| R-11 | RLS complexity causes subtle bugs or performance cost | 3 | 3 | 9 | SQL-level policy tests, benchmarks in P2 and P8, fail-closed defaults | Lead engineer | Query plans degrade |
| R-12 | Time calculations (SLA, DST, holidays) wrong → contractual disputes | 3 | 4 | 12 | Pure calculator module, property-based tests (hypothesis), injectable clock, published metric definitions | Engineering | Customer SLA dispute |
| R-13 | Unverified infrastructure licences (KNOWN level in register) | 2 | 3 | 6 | Phase 1 verifies upstream LICENSE files at pinned versions before adoption | Engineering | Phase 1 gate |
| R-14 | Fast-moving toolchain majors (TypeScript 7, Vite 8, Django minors) break builds | 3 | 2 | 6 | Lockfiles, Renovate-style review (self-hosted), pin TS 6 if needed | Frontend | Build breaks on upgrade |
| R-15 | AI-generated code accepted without adequate review | 3 | 4 | 12 | Phase gates, mandatory human code review, tests before claims, no "complete" without evidence | Sponsor | Review skipped |
| R-16 | Insider with DB owner credentials tampers with audit | 2 | 4 | 8 | Hash chain + external anchors, separation of DB owner and app admin duties, OS-level audit | Security owner | Chain verification failure |
| R-17 | Planning inputs (scale, RPO/RTO, retention) remain unconfirmed | 3 | 3 | 9 | Defaults recorded (D-015/018/023); revisit at P5 and P8 | Product owner | Not confirmed by P5 |
