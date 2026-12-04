# CSLMS — Customer and Software Lifecycle Management System

Self-hosted, FOSS platform unifying customer intake, triage, requirements, change control, agile delivery, QA and releases. It provides end-to-end traceability and strict multi-tenant isolation.

* Governing spec: `cslms_master_functional_and_technical_specification` v2.0-FINAL
* **Status: Release candidate 1.0.0-rc1 — Phases 1–4 complete.** All functional modules (portal, support/SLA, requirements & risk, CCB, agile/SCM, QA, releases, reporting) are implemented. See `docs/07-release-readiness.md` for verification results and the go-live checklist.

| Doc | Purpose |
|---|---|
| [docs/01-spec-revalidation.md](docs/01-spec-revalidation.md) | 18 findings on the spec and how each is resolved |
| [docs/02-architecture.md](docs/02-architecture.md) | Architecture as built, isolation walls, ADR-0019 |
| [docs/03-database-design.md](docs/03-database-design.md) | Full schema for all modules, RLS contract, integrity rules |
| [docs/04-phase-plan.md](docs/04-phase-plan.md) | Phases 2–4 module delivery |
| [docs/05-traceability.md](docs/05-traceability.md) | Requirement → code → test matrix |
| [docs/07-release-readiness.md](docs/07-release-readiness.md) | Security scan, load test, backup/restore drill, open items |
| [docs/09-developer-guide.md](docs/09-developer-guide.md) | **Start here as a developer:** architecture, request and business flows, extension recipes, testing |

## Run the stack (Docker Compose)

```bash
cd deploy
cp .env.example .env            # fill in every secret
docker compose --env-file .env up -d --build          # add  --profile dev  for the Mailpit mail catcher (:8025)
docker compose exec -e CSLMS_BOOTSTRAP_PASSWORD='<strong password>' api   python -m app.cli bootstrap --org-name "Your Company" --org-code VEND   --admin-email admin@yourco.com --admin-name "Platform Admin"
# optional demo data (refused when CSLMS_ENVIRONMENT=production):
docker compose exec -e CSLMS_DEMO_PASSWORD='<password>' api python -m app.cli seed-demo
```

Open `http://localhost:8080/portal/` (customers) or `http://localhost:8080/workspace/` (staff). The API is only reachable through the web proxy, at `/api/v1/...`.

## Operations

| Task | Command |
|---|---|
| Backup (DB dump + attachments + audit anchor + checksums) | `deploy/scripts/backup.sh <project> deploy/.env backups` |
| Restore into a clean stack (prints RTO) | `deploy/scripts/restore.sh backups/<timestamp> <new-project> deploy/.env` |
| Verify audit chain | `docker compose exec api python -m app.cli verify-audit` |
| Kubernetes | `helm upgrade --install cslms deploy/helm/cslms -f my-values.yaml` (create the `cslms-secrets` Secret first) |
| CI test ingest / deploy hooks | Create a service account + token (`POST /api/v1/service-accounts`, `/tokens`), then call `/api/v1/test-runs/{id}/import` or `/api/v1/releases/{id}/deployments` with `Authorization: Bearer cslms_pat_…` |
| Load test | `python deploy/scripts/loadtest.py --base http://localhost:8080 --users 100 --duration 60 --password …` |

WAL archiving runs continuously in the Compose `db` service (segment switch at least every 5 min → RPO ≤ 5 min on the host). For production, ship WAL off-host with pgBackRest.

## Develop and test

```bash
cd backend
python -m venv .venv && .venv/Scripts/pip install -e ".[dev]"     # Windows; use .venv/bin on Linux
.venv/Scripts/python -m pip_audit                                  # dependency vulnerability audit
docker run -d --name cslms-test-pg -e POSTGRES_PASSWORD=postgres -p 5433:5432 postgres:16
#   (later sessions: docker start cslms-test-pg)
.venv/Scripts/python -m pytest -q          # creates DB cslms_test, migrates as owner, runs API as the RLS-bound app role
.venv/Scripts/python -m ruff check app migrations tests
.venv/Scripts/python -m app.worker         # outbox, e-mail, webhooks, SLA escalations (separate process)

cd ../frontend && npm install && npm run dev   # http://localhost:5173/portal/  (proxies /api to :8000)
npm run build && npx vitest run
```

Use `CSLMS_TEST_SUPERUSER_URL` to point the tests at another PostgreSQL. API docs are at `/api/docs` in non-production environments.

## Layout

```
backend/
  app/core/         config, db context binding, rbac catalog, security, audit+outbox, errors, sanitize
  app/modules/      identity · admin · tickets · workflow (FSM) · sla · triage · attachments ·
                    notifications · requirements · ccb · dev (sprints/boards) · scm · qa · releases ·
                    reports · platform
  app/worker.py     background worker
  migrations/sql/   0001_schema.sql (all modules) · 0002_security.sql (RLS, grants) · 0004…0006 (phases 2–4)
  tests/            isolation (SEC-T*), workflow E2E, auth/audit, unit
frontend/           React+TS+Vite: src/portal (customers) · src/workspace (staff) · src/shared; nginx.conf
deploy/             docker-compose.yml, helm/cslms, scripts/ (backup, restore, loadtest), postgres bootstrap
docs/
```
