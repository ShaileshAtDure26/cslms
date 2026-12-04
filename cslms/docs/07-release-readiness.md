# CSLMS 1.0.0-rc1 — Release Readiness Report

_Date: 20 Nov 2026 · Scope: spec §9.3 "Definition of Done" · Environment: single developer laptop (Docker Desktop, 18 vCPU / 8 GB VM)_

## 1. Summary

| Gate (spec §9.3) | Result |
|---|---|
| 1. Zero critical security / isolation / privacy / workflow-bypass failures | **Met.** 89/89 backend tests pass, covering SEC-T01/02/03/05/06/07/08/10, RLS walls, internal-note isolation and workflow bypass. OWASP ZAP baseline: **0 failures**. |
| 2. No unmitigated High findings | **Met.** pip-audit and npm audit: **0 known vulnerabilities**, after remediating 48 Python and 8 npm advisories. Three ZAP warnings are accepted below. |
| 3. Traceability complete | **Met for every defined requirement ID** (`05-traceability.md`). Some IDs are referenced but never defined in the spec (F-08); the spec owner needs to resolve those. |
| 4. Clean deploy + backup/restore | **Met on Docker Compose.** Deployed from empty volumes, backed up, and restored into a separate clean stack in **13–21 s**. Audit chain and anchor verified. **Not yet done on a clean Ubuntu 22.04 host, or with Helm on a real cluster.** |
| NFR-07 performance | **Met at 300 concurrent virtual users** (≈ 466 req/s) on the laptop. **Not verified at the spec scale** of 500 staff + 5,000 portal users. See §4. |

**Recommendation:** ready for a **pilot / staging deployment**. Production go-live needs the three open items in §6.

## 2. Security verification

* **Automated suite:** 89 integration tests against PostgreSQL 16, with the API running as the non-owner RLS role.
* **OWASP ZAP baseline (v2.x stable, portal and workspace):** 65 rules passed, 0 failures. First run: 5 warnings, of which 3 were fixed:
  * Permissions-Policy and cross-origin isolation headers (COEP/COOP/CORP) added to every response.
  * nginx dropped the security headers on asset responses, because `add_header` in a location replaces the inherited ones. Fixed.
  * HTML shells are now `no-cache`.
* **Accepted warnings:**
  * Storable/cacheable: content-hashed static assets, cached on purpose; they contain no user data.
  * Suspicious comments: inside a minified third-party bundle.
  * Modern web application: informational.
* Reports: `docs/zap-baseline-portal.html`, `docs/zap-baseline-workspace.html`.
* **Dependency audit:**
  * Remediated: Starlette, cryptography, PyJWT and pytest advisories (FastAPI 0.165 / Starlette 1.10, cryptography 50, PyJWT 2.15), React Router (→ 7.18), and Vite/Vitest (dev tooling).
  * SQLAlchemy is held on 2.0.x. It has no advisories, and 2.1's compiled extension is blocked by Windows Application Control on developer machines.
* **Licences:** every runtime dependency is permissive (MIT, BSD, Apache-2.0, PSF, ISC, MPL-2.0 for `certifi`, Unlicense). The browser bundle is MIT-only.
* **Bundle separation:** none of the staff-only screens (CCB, QA, releases, impact analysis, deployments) are in the customer portal bundles.

## 3. Defects found by this verification and fixed

| # | Found by | Defect | Fix |
|---|---|---|---|
| 1 | Clean Compose start | Windows CRLF line endings in `01-roles.sh`, so the database never initialised | Normalised 59 files to LF; `.gitattributes` enforces LF |
| 2 | Clean Compose start | nginx could not render its config on the read-only root filesystem | conf.d tmpfs owned by the nginx uid |
| 3 | Backup drill | **WAL archiving silently failing** (79 failed attempts), so the RPO was not met | Archive ownership fixed at container start; 8 segments archived on verification |
| 4 | Backup drill | Connection budget: 8 workers × 30 = 240 > `max_connections` 100 | Pool 10 + 5 per worker, `max_connections` 200, budget documented |
| 5 | Restore drill | `pg_restore` failed on an extension comment | `--no-comments` |
| 6 | API re-created | **nginx kept the stale API IP**, giving 502 until restarted | nginx re-resolves through platform DNS (Docker / kube-dns); verified with a forced IP change |
| 7 | Load test | **Global audit-chain lock serialised every write** (`Lock:advisory`); `POST comment` p50 was 1.37 s | Lock-free inserts; a single sealer assigns the hash chain within seconds; immutability rules unchanged |
| 8 | Load test + migration | **The old chain verifier assumed `seq` order, which breaks under concurrent writes** | Chain order = seal order; migration recovers legacy order by following hash links |
| 9 | Load test | Comment lists unpaginated (≈1,500 rows per response) | Pages of 100 + "load earlier" (REP-06) |
| 10 | Load test | Fixed 2 API workers | `WEB_CONCURRENCY` (default 4) |

## 4. Performance (NFR-07)

* **Workload:** mixed virtual users at the spec's 1:10 staff-to-portal ratio. Think time is 0.2–1.0 s, so each virtual user is roughly 10× more active than a human.
* **Method:** the generator runs inside the Docker network across 6 processes. A single-process generator, or one running through Docker Desktop's port forwarding, was proven to be the bottleneck by independent curl probes (7 ms server responses while the tool reported over 1 s).

| Virtual users | Throughput | CRUD p95 | Search / queue / dashboard p95 | Errors |
|---|---|---|---|---|
| 300 | 466 req/s | **47–62 ms** (target < 200) | **49–82 ms** (target < 1,500) | 0 |
| 600 | 449 req/s (saturated) | 1.8–1.9 s | 1.3–1.9 s | 0 |

* **Bottleneck:** API CPU (8 workers on one laptop VM). PostgreSQL stays below 25% and the database is not the bottleneck.
* **Scaling:** capacity grows with more API replicas (Helm `api.replicas`).
* **Phase 8.8 re-test (21 Nov 2026), human pace.** 5,500 virtual users at the spec's 1:10 ratio, 5–15 s between actions, generator inside the Docker network (Python, 14 processes) on the **same 18-core / 8 GB laptop VM** as the stack:

| Run | API workers | Throughput | Median | p95 | Errors | Finding |
|---|---|---|---|---|---|---|
| 1 | 4 | 319 req/s | ~3.1 s | ~15 s | 0 | API workers saturated (350% CPU) |
| 2 | 12 | 210 req/s | ~8.6 s | ~35 s | 0 | Did not scale: nginx opened a new TCP connection per request |
| 3 | 12, nginx keep-alive fix | **460 req/s** | **25–60 ms** | 2.5–3.1 s | **0** | Tail latency from co-located generator and bursts |

* **Defect found and fixed:** nginx used a variable `proxy_pass` (to re-resolve the API after restarts), which disables upstream connection pooling. Under load this exhausted ephemeral ports (`connect() failed (99: Address not available)`) and returned 502s. Now an `upstream` block with `server … resolve` (nginx ≥ 1.27.3) keeps both properties: pooled keep-alive connections and DNS re-resolution.
* **Server capacity (oha, 200 concurrent, no Python generator):** authenticated single-item read **1,019 req/s, p95 306 ms** (was 555 req/s with 502s); list 666 req/s, p95 434 ms; un-authenticated health 4,027 req/s. 5,500 people at human pace need ≈ 370–1,100 req/s, so one node is at the edge.
* **Conclusion:** the p95 targets are **not certified** on this hardware. Production sizing: at least 2 API replicas (8–12 workers each) on nodes separate from PostgreSQL, and the load generator on separate machines; re-run `loadtest.py --think-min 5 --think-max 15 --users 5500` there.
* **Optimisation candidate:** each authenticated request re-loads the principal (user, grants, policy) from PostgreSQL: about 16 ms of API CPU per request. A short-lived principal cache with cross-worker invalidation (Valkey pub/sub on status/role change) would raise capacity, but must keep deactivation immediate, a SCIM requirement.
## 5. Recovery (NFR-04)

| Measure | Target | Result |
|---|---|---|
| RTO (restore into a clean stack) | < 2 h | **13–21 s** for the demo data set (≈5k audit rows, 1.7 MB dump). It scales with data volume; re-measure with production-sized data. |
| RPO | < 15 min | Continuous WAL archiving with `archive_timeout=300` (≤ 5 min), verified. **Off-host (Phase 8.8):** the `offsite` service (rclone) copies the WAL archive and every base backup to an S3-compatible bucket with no-overwrite semantics; rehearsed against the dev SeaweedFS store: 44 WAL segments plus a base backup shipped; `fetch-offsite.sh latest` pulled them back and all SHA-256 checksums verified. Production: point `CSLMS_OFFSITE_*` at a bucket with object lock or versioning in another region. |
| Integrity after restore | — | Same row counts, RLS on all 49 tables, roles without BYPASSRLS, audit chain intact, anchor matches, tenant-filtered portal confirmed |

## 6. Open items before production go-live

1. **Deploy on the target platform:**
   * Clean Ubuntu 22.04 host (Compose), or Helm on the real cluster with an RWX storage class.
   * Off-host WAL shipping (pgBackRest).
   * A quarterly restore drill on production-sized data.
2. **Load test at spec scale** (500 staff + 5,000 portal) on production-class nodes with N API replicas. If more database connections are needed, put PgBouncer (transaction mode) in front of the database.
3. **Product Owner decisions:**
   * F-05 ticket key format.
   * F-02 added roles.
   * The open Phase 0 question of the operating model.
   * Undefined requirement IDs (F-08).
4. **Deferred features** (`04-phase-plan.md`):
   * External OIDC IdP federation.
   * Markdown rendering.
   * S3 attachment backend.
   * Outbound PR status checks.
   * Board WIP limits.
5. **Penetration test:** the spec's "full security penetration test suite" beyond the ZAP baseline, i.e. an authenticated active scan or an external test.
