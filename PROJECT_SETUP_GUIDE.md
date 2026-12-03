# CSLMS — Project Setup Guide

**Last verified:** 3 Dec 2026 (local workspace inspection)

This guide is based on what is **actually present** in this workspace, plus the intended application layout reconstructed from the failed download inventory (`___All_Errors.txt`) and Phase 0 documentation. It does **not** invent missing source code or secret values.

---

## 0. Critical blocker (read first)

**You cannot start the frontend or backend from this workspace today.**

| Location | What it should contain | What is actually here |
|---|---|---|
| `cslms/` | Full app: `backend/`, `frontend/`, `deploy/`, `docs/`, `README.md` | Almost empty: `.gitattributes`, `alembic.ini`, pytest/ruff caches, broken `.venv` |
| `__cslms/` | Another copy / partial extract of the same tree | Empty shells + `*_Error.txt` download failure stubs + broken `.venv` |
| `CSLMS Phase 0/docs/` | Architecture / ADR / planning docs | Present and readable |
| Root docs | `architecture.md`, `decisions-log.md`, Word scope docs | Present |

Evidence:

- `___All_Errors.txt` records a SharePoint/OneDrive-style download failure (`ExceptionType: WebException`, CorrelationId `66824663-fb9f-4c57-89ce-08b686b089bb`, 30 Nov 2026). Roughly **12,000+** paths failed, including nearly all application source.
- Official Phase 0 status (`CSLMS Phase 0/docs/project-status.md`) states: **“Code | None written (by design)”** for the approved Django roadmap.
- Separately, the missing-file list shows a **substantial FastAPI implementation** that *did* exist elsewhere (tests through phase 9, portal/workspace UI, Compose/Helm). That code did **not** land on this machine.

### What you must obtain before following the run steps

Recover a complete `cslms/` tree that includes at least:

- `cslms/README.md`
- `cslms/backend/pyproject.toml`
- `cslms/backend/app/main.py`
- `cslms/frontend/package.json`
- `cslms/deploy/docker-compose.yml`
- `cslms/deploy/.env.example`

Ask the person who previously had the working copy (ruff cache path suggests `C:\Users\BG Pal\Downloads\Customer-Software-Lifecycle-Management\...`) to re-share via git remote, zip, or a successful OneDrive/SharePoint sync — **not** a partial folder download.

Until that lands, sections 7–11 below are the intended procedure, not something that can be executed successfully here.

---

## 1. Project overview and technology stack

### Product

**CSLMS (Customer Software Lifecycle Management)** — self-hosted platform for customer requests, support/SLA, change control, engineering/QA/releases, reporting, and admin, with strict tenant isolation.

### Two stacks you will see documented (do not mix them blindly)

| Aspect | Phase 0 *proposal* (`CSLMS Phase 0/docs/`) | Implemented tree that failed to download (`cslms/` inventory) |
|---|---|---|
| Status | Proposed / awaiting approval; no code by design | Appears to have been a working multi-phase codebase |
| Backend | Django 6.x + DRF + gunicorn | **FastAPI** + SQLAlchemy + Alembic + Uvicorn (packages in broken `__cslms` venv: FastAPI 0.165, SQLAlchemy 2.0.58, asyncpg, Alembic, Pydantic Settings, Argon2, Redis client, pytest, ruff, …) |
| Frontend | React 19 + Vite; `portal` + `workspace` + `shared` | Same shape: `frontend/src/portal`, `frontend/src/workspace`, `frontend/src/shared`, Vite (`vite.config.ts`) |
| Auth (proposal) | django-allauth, DB sessions, MFA, OIDC/SAML | Inventory shows JWT/refresh cookies, MFA, SSO, SAML, SCIM modules under `app/modules/identity` and `admin` |
| Jobs | Celery + Valkey + outbox | `app/worker.py` present in inventory; Redis client in venv |
| DB | PostgreSQL (+ RLS) | PostgreSQL via asyncpg + SQL migrations under `migrations/sql/` |
| Deploy | Docker Compose (proxy, web, worker, db, valkey, mailpit) | `deploy/docker-compose.yml`, override, Helm chart, Postgres init scripts |

**Operational rule:** Once you restore `cslms/`, trust **that tree’s README / `docs/09-developer-guide.md` / `pyproject.toml` / `package.json`** over Phase 0 ADRs if they disagree. Phase 0 ADRs still describe the *approved target* architecture if you are starting greenfield instead of restoring the FastAPI tree.

### Intended restored layout (from download inventory)

```text
cslms/
  README.md
  .gitignore
  backend/
    pyproject.toml
    Dockerfile
    alembic.ini
    app/
      main.py                 # FastAPI entry
      cli.py
      models.py
      worker.py
      core/                   # config, db, security, rbac, audit, …
      modules/                # identity, tickets, sla, workflow, admin, …
    migrations/
      env.py
      sql/0001_schema.sql …   # phased SQL migrations
      versions/               # Alembic revisions
    tests/                    # pytest suite (auth, isolation, phases 2–9)
  frontend/
    package.json
    package-lock.json
    vite.config.ts
    tsconfig.json
    portal/index.html
    workspace/index.html
    src/portal/ …
    src/workspace/ …
    src/shared/               # api.ts, auth.tsx, ui, …
    nginx.conf
    Dockerfile
  deploy/
    docker-compose.yml
    docker-compose.override.yml
    .env.example              # placeholders only — copy to .env locally
    postgres/init/01-roles.sh
    scripts/                  # backup, restore, loadtest, mail-relay
    helm/cslms/ …
  docs/
    01-spec-revalidation.md … 09-developer-guide.md
```

---

## 2. Prerequisites and required software versions

### Currently installed on this machine (3 Dec 2026)

| Tool | Detected version | Notes |
|---|---|---|
| Node.js | **v16.20.1** | Too old for modern Vite/React 19 tooling. Install **Node 20 LTS or 22/24 LTS** (Phase 0 proposes Node 24 LTS for builds). |
| npm | 8.19.4 | Comes with Node 16; upgrade with Node. |
| Python | **3.14.4** (system) | Fine for host tooling. Restored project previously used **CPython 3.12** bytecode in caches; prefer **3.12 or 3.13** to match `pyproject.toml` once available. |
| Docker | 29.6.2 | Installed; confirm Docker Desktop is **running** before Compose. |
| Git | (use your installed git) | Prefer cloning from a real remote once available. |

### Recommended prerequisites (after source is restored)

1. **Git**
2. **Docker Desktop** (Engine + Compose) — primary path for Postgres, Redis/Valkey, API, worker, frontend proxy
3. **Node.js 20+** (LTS) + npm
4. **Python 3.12 or 3.13** (+ `pip` / `venv`) for local non-Docker backend work
5. Optional: Make (if README uses `make up` / `make test`)

### Compatibility checks (run after installing)

```bash
# From any folder
node -v          # expect v20+ or v22/v24
npm -v
python --version # or py -3.12 --version on Windows
docker version
docker compose version
```

---

## 3. Frontend setup instructions

**Folder:** `cslms/frontend/`

### Expected stack (inventory + Phase 0)

- React + TypeScript + Vite
- Two entry points: **portal** (customers) and **workspace** (staff)
- Shared client/auth/UI under `src/shared/` (`api.ts`, `auth.tsx`)
- Production static serving via Nginx (`nginx.conf`, `Dockerfile`)

### Steps (after source restore)

```bash
cd cslms/frontend
cp ../deploy/.env.example ../deploy/.env   # only if not already done at deploy level
npm ci                    # preferred when package-lock.json exists
# or: npm install
```

Dev start command will be defined in `package.json` scripts (not present locally). Typical Vite patterns to look for:

```bash
npm run dev
# or separate:
npm run dev:portal
npm run dev:workspace
```

Open the URLs printed by Vite (often `http://localhost:5173` or dual ports). Confirm the browser Network tab calls the API base URL configured for the backend.

**Do not invent** `VITE_*` variable names until you read the restored `package.json`, `vite.config.ts`, and `src/shared/api.ts`.

---

## 4. Backend setup instructions

**Folder:** `cslms/backend/`

### Expected stack (from failed-download inventory + leftover venv packages)

- FastAPI app entry: `app/main.py`
- SQLAlchemy + asyncpg
- Alembic (`alembic.ini` still present locally)
- Pydantic Settings / python-dotenv for configuration
- Argon2 password hashing, Redis client, pytest, ruff
- Module packages: identity, tickets, workflow, sla, triage, attachments, notifications, admin, CCB, requirements, QA, releases, reports, SCM, servicedesk, …

### Local (non-Docker) sketch — confirm against restored README

```bash
cd cslms/backend
python -m venv .venv

# Windows (bash / Git Bash)
source .venv/Scripts/activate
# Windows CMD: .venv\Scripts\activate.bat
# Linux/macOS: source .venv/bin/activate

pip install -U pip
pip install -e ".[dev]"     # exact extra name comes from pyproject.toml
# or: pip install -e .
```

Run migrations and API only after DB is up and env vars are set (sections 5–6):

```bash
# Exact commands belong in restored README / docs/09-developer-guide.md.
# Likely patterns:
alembic upgrade head
uvicorn app.main:app --reload --host 0.0.0.0 --port 8000
```

Health endpoints expected by tests (from pytest nodeids): exercise `/health`-style routes once the app boots (`test_health_endpoints`).

---

## 5. Environment variable configuration

**Never commit real secrets. Never paste production credentials into chat or docs.**

### Files (once restored)

| File | Purpose |
|---|---|
| `cslms/deploy/.env.example` | Checked-in placeholders — **source of truth for variable names** |
| `cslms/deploy/.env` | Local secrets (was in the failed download list; treat as sensitive if you recover it) |
| Backend settings module | Inventory: `app/core/config.py` (+ `settings_store.py`) |
| Frontend env | Likely Vite `import.meta.env` — read `api.ts` / Vite config |

### Setup

```bash
cd cslms/deploy
cp .env.example .env
# Edit .env in a local editor. Fill only values you control.
```

### Categories to expect (names are illustrative until `.env.example` is restored)

| Category | Why it exists | Example of what to put (placeholders only) |
|---|---|---|
| Application environment | `dev` / `staging` / `production` behaviour | `APP_ENV=dev` |
| Secret keys | Token/session signing | Long random string from a secret generator |
| Database URL | asyncpg / SQLAlchemy DSN | Host, port, db name, user, password matching Compose |
| Redis/Valkey URL | Rate limits / broker / cache | Matching Compose service |
| CORS / public URLs | Browser → API origin | Frontend origin(s) |
| SMTP / Mailpit | Outbound mail in dev | Mailpit host from Compose |
| MFA / SSO / SAML | Optional IdP settings | Leave disabled for local smoke unless docs say otherwise |
| Object storage / file path | Attachments | Local volume path in Compose |
| AI features | Opt-in assistance (phase 9 tests) | Leave unset/disabled unless you intentionally enable |

If `.env.example` is missing after restore, **stop** and obtain it — do not invent a production-like secret set.

---

## 6. Database setup and connection

### Expected database

- **PostgreSQL** (Phase 0 proposes PostgreSQL 18; use the image tag in restored `docker-compose.yml`)
- Role bootstrap script inventory: `deploy/postgres/init/01-roles.sh` (owner / app / reporting style roles are part of the isolation design)
- Schema via SQL files `migrations/sql/0001_schema.sql` … and Alembic `migrations/versions`

### Recommended path: Docker Compose

```bash
cd cslms/deploy
docker compose up -d db
# wait until healthy, then run migrate job or:
docker compose run --rm <migrate-or-api-service> …
```

Exact service names come from `docker-compose.yml` (inventory also lists Helm templates: `api`, `web`, `worker`, `migrate-job`).

### Connection requirements

1. Postgres listening on the Compose network (and optionally published localhost port).
2. Credentials in `.env` matching init scripts.
3. Migrations applied before API traffic.
4. App DB role should **not** be the owner role if RLS isolation tests are part of your verification (`test_app_role_is_not_owner_and_cannot_bypass`).

### Local verification ideas

```bash
docker compose -f cslms/deploy/docker-compose.yml ps
docker compose -f cslms/deploy/docker-compose.yml logs db --tail 100
# Then hit backend readiness once API is up (path from README — often /healthz or /readyz)
```

---

## 7. Required commands to install dependencies

Run these **only after** a complete `cslms/` tree exists.

### Option A — full stack via Compose (preferred)

```bash
cd cslms/deploy
cp .env.example .env          # then edit secrets locally
docker compose pull           # if images/base pulls are used
docker compose build
```

### Option B — hybrid (DB/cache in Docker, apps on host)

```bash
# Terminal 1 — infrastructure
cd cslms/deploy
docker compose up -d db redis   # exact service names from compose file
# (Valkey may be named valkey or redis)

# Terminal 2 — backend deps
cd cslms/backend
python -m venv .venv
source .venv/Scripts/activate   # adjust for your shell
pip install -U pip
pip install -e ".[dev]"

# Terminal 3 — frontend deps
cd cslms/frontend
npm ci
```

---

## 8. Step-by-step: start backend and frontend

### Path 1 — Compose brings everything up

```bash
cd cslms/deploy
docker compose up -d
docker compose ps
docker compose logs -f api     # or web / backend service name from compose
```

Then open the frontend URL exposed by the `web` / proxy service (see compose ports + README).

### Path 2 — local processes

1. Start infrastructure (`db`, Redis/Valkey, Mailpit) with Compose.
2. Apply migrations (Alembic / project CLI — see README).
3. Start API:

```bash
cd cslms/backend
source .venv/Scripts/activate
uvicorn app.main:app --reload --port 8000
```

4. Start worker if required for notifications/SLA:

```bash
cd cslms/backend
source .venv/Scripts/activate
# command from README — inventory file: app/worker.py
```

5. Start frontend:

```bash
cd cslms/frontend
npm run dev
```

**Order matters:** database → migrations → API (+ worker) → frontend.

---

## 9. How to verify everything is working

Use this checklist after restore:

| Check | How | Pass criteria |
|---|---|---|
| Compose healthy | `docker compose ps` | db / api / web (and worker if required) healthy/up |
| API process | OpenAPI or health URL from README | HTTP 200 |
| Frontend loads | Browser to Vite or Nginx URL | No blank error page |
| FE → BE | Browser DevTools → Network | API calls return 200/401 (not connection refused / CORS hard-fail) |
| Auth smoke | Login with seeded user from docs | Access + refresh cookie behaviour per tests |
| Isolation smoke | `pytest` security tests | Prefer `tests/test_security_isolation.py` |
| Full suite (optional) | `cd cslms/backend && pytest` | Previously green suite included phases 2–9 |

Example API checks (adjust paths to restored OpenAPI):

```bash
curl -sS http://localhost:8000/healthz
curl -sS http://localhost:8000/readyz
curl -sS http://localhost:8000/openapi.json | head
```

Frontend: open portal and workspace entrypoints; confirm shared auth can reach identity routes.

---

## 10. Common startup errors and solutions

| Symptom | Likely cause | What to do |
|---|---|---|
| Almost no `.py` / `.tsx` files; many `*_Error.txt` | Failed cloud download (current workspace) | Re-obtain full `cslms/` from git or a complete archive |
| `package.json` / `pyproject.toml` not found | Incomplete tree | Same as above |
| `npm ERR! engine` / Vite fails on Node 16 | Node too old on this machine | Install Node 20+ LTS; reopen terminal |
| `ModuleNotFoundError` / broken `.venv` | Copied venv from another machine | Delete `.venv`, recreate, reinstall from `pyproject.toml` |
| DB connection errors | Postgres not running / wrong DSN | `docker compose up -d db`; fix `.env`; wait for healthy |
| Migrations fail on roles | Init scripts not applied | Ensure `deploy/postgres/init` ran on a fresh volume |
| CORS errors in browser | Frontend origin not allowed | Align Vite URL with backend CORS settings |
| Login always generic error / lockout | Rate limit / seeded user missing | Use documented seed users; check Redis; read identity docs |
| Docker commands hang | Docker Desktop not running | Start Docker Desktop; `docker version` must return Engine info |
| Port already in use | Another process on 5432/8000/5173 | Stop the other process or change published ports in override |

---

## 11. How to stop and restart

### Compose

```bash
cd cslms/deploy
docker compose stop          # stop containers, keep volumes
docker compose start         # restart same containers
docker compose down          # remove containers/network; volumes usually kept
docker compose down -v       # DANGER: deletes DB volumes
docker compose up -d         # full start
```

### Local processes

- Frontend: `Ctrl+C` in the npm terminal, then `npm run dev` again.
- Backend: `Ctrl+C` in the uvicorn terminal, then relaunch uvicorn.
- Worker: `Ctrl+C`, then relaunch worker command.
- Leave DB/Redis containers running unless you need a clean slate.

---

## 12. Important configuration files and their purposes

| Path | Purpose |
|---|---|
| `cslms/README.md` | Primary quick start (missing until restore) |
| `cslms/docs/09-developer-guide.md` | Developer workflow (missing until restore) |
| `cslms/backend/pyproject.toml` | Python deps, scripts, tool config |
| `cslms/backend/alembic.ini` | Alembic migration config (**present** locally) |
| `cslms/backend/app/main.py` | FastAPI application entry |
| `cslms/backend/app/core/config.py` | Settings / env binding |
| `cslms/backend/app/core/db.py` | Database engine/session |
| `cslms/backend/app/core/security.py` / `rbac.py` | AuthN / AuthZ helpers |
| `cslms/backend/migrations/sql/*.sql` | Phased schema + security SQL |
| `cslms/frontend/package.json` | npm scripts and JS deps |
| `cslms/frontend/vite.config.ts` | Dev server, aliases, multi-page build |
| `cslms/frontend/src/shared/api.ts` | HTTP client used by both UIs |
| `cslms/frontend/src/shared/auth.tsx` | Browser auth state |
| `cslms/deploy/docker-compose.yml` | Local/pilot orchestration |
| `cslms/deploy/.env.example` | Env var template (no secrets) |
| `cslms/deploy/postgres/init/01-roles.sh` | DB role bootstrap |
| `CSLMS Phase 0/docs/architecture.md` | Proposed Django modular monolith architecture |
| `CSLMS Phase 0/docs/phase-plan.md` | P0–P9 roadmap |
| `CSLMS Phase 0/docs/project-status.md` | Resume point for Phase 0 |
| `___All_Errors.txt` | Manifest of files that failed to download into this workspace |

---

## 13. Application flow (simple language)

### How the application is meant to start

1. Infrastructure containers start (PostgreSQL, Redis/Valkey, optional Mailpit).
2. DB roles/schema migrate.
3. API process loads settings, connects to DB, mounts module routers.
4. Worker process consumes async jobs (notifications, SLA, imports, …).
5. Frontend (portal and/or workspace) loads in the browser and calls the API.

### Frontend ↔ backend communication

- Browser apps call REST JSON endpoints under a versioned API prefix (Phase 0: `/api/v1`; confirm in restored OpenAPI).
- Shared TypeScript client (`src/shared/api.ts`) centralizes base URL, credentials/cookies, and error handling.
- Staff UI (`workspace`) and customer UI (`portal`) are separate bundles so customers never download internal screens; **authorization still happens on the server**.

### Authentication and authorization (from tests + Phase 0 docs)

- Login issues credentials; browser refresh cookie is HttpOnly and rotates (`test_browser_refresh_cookie_is_httponly_and_rotates`).
- MFA enrolment/enforcement exists.
- Suspension takes effect immediately (server-side session/token state).
- RBAC + tenant scope filter every query; customer projections hide internal fields.
- Optional SSO/SAML/SCIM for enterprise identity.

### API request / response handling

1. Request hits API (directly or via Nginx).
2. Auth middleware builds a principal (user, roles, tenant scope).
3. Route handler validates input (Pydantic / serializers).
4. Service layer mutates/reads data inside a transaction; audit/outbox rows written for sensitive actions.
5. Response is JSON; errors should be consistent problem responses (Phase 0 specifies RFC 9457 `application/problem+json`).

### Database operations

- SQLAlchemy/asyncpg (implemented tree) or Django ORM (Phase 0 proposal).
- Migrations version schema.
- PostgreSQL RLS may act as a second isolation wall (ADR-0005 — proposed).
- Append-only audit with verification tests.

### Important modules (implemented inventory)

| Module area | Responsibility |
|---|---|
| `identity` | Login, tokens, MFA, SSO, SAML |
| `tickets` / `workflow` / `triage` | Work items and lifecycle |
| `sla` / `servicedesk` | Calendars, clocks, escalations, KB, CSAT, inbound mail |
| `attachments` | Upload/download with type allowlists |
| `ccb` / `requirements` / `dev` / `qa` / `releases` | Change control and engineering lifecycle |
| `notifications` / `reports` | Delivery and dashboards/exports |
| `admin` | Console, privacy/erasure, SCIM, service accounts |
| `platform` | Health/ready and cross-cutting platform routes |

---

## 14. Final verification status for this workspace (3 Dec 2026)

| Item | Status |
|---|---|
| Frontend running | **No** — source missing |
| Backend running | **No** — source missing |
| FE ↔ BE integration | **Not verified** |
| Database connection | **Not verified** (Compose/DB not started; no app to connect) |
| Dependencies installed | **Not done** — no `package.json` / `pyproject.toml` to install from; existing `.venv` copies are broken/incomplete |
| Secrets / `.env` | **Not created** (correct: would be dummy config). Recover `.env.example` with the source tree |
| Phase 0 documentation | Readable under `CSLMS Phase 0/docs/` |
| Node compatibility | **Fail today** — Node 16 installed; upgrade required even after restore |
| Docker | Binary present; Engine availability must be confirmed when you restore the app |

### What could not be verified

- Exact npm scripts, ports, and Compose service names
- Exact environment variable names and defaults
- Seed users / bootstrap admin credentials
- Whether the restored project should follow the FastAPI tree or a greenfield Django Phase 1
- Any external IdP, SMTP, Git, or AI provider integrations

---

## 15. Immediate next actions for you

1. **Obtain a complete `cslms/` source tree** (git clone preferred) including README, backend, frontend, and deploy.
2. **Upgrade Node.js** to 20+ LTS on this machine.
3. Prefer **Python 3.12/3.13** for the backend venv unless the restored `pyproject.toml` requires otherwise.
4. Start Docker Desktop; copy `deploy/.env.example` → `deploy/.env`; fill placeholders only.
5. Follow section 8 using the restored README as the override if any command differs.
6. Re-run the verification checklist in section 9.

When the complete source is available in this folder, this guide can be updated with the exact commands and ports from the real README without guesswork.
