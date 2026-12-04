# CSLMS Startup Guide

**Audience:** a developer setting up CSLMS on a new machine, starting from nothing.

Commands are written for **Git Bash on Windows**. On Linux or macOS, replace `.venv/Scripts/` with `.venv/bin/`. PowerShell equivalents are noted where they differ.

There are two ways to run CSLMS:

| | Path A: full stack in Docker | Path B: local development |
|---|---|---|
| Use it for | Trying the system, demos, production-like testing | Writing code (hot reload, debugger) |
| Runs in Docker | Everything | PostgreSQL (and optionally Valkey and Mailpit) |
| Runs on your machine | Only the browser | API, worker, Vite dev server |
| URL | http://localhost:8080 | http://localhost:5173 |

---

## 1. Prerequisites

| Software | Version | Needed for | Check |
|---|---|---|---|
| Git | any recent | cloning | `git --version` |
| Docker Desktop | 4.x with Compose v2 | both paths (the database always runs in Docker) | `docker compose version` |
| Python | **3.12 or newer** (the Docker image uses 3.12; 3.14 also tested) | Path B backend, tests | `python --version` |
| Node.js | **20.19+ or 22.12+** (22 LTS recommended) | Path B frontend, frontend tests | `node --version` |
| npm | 10+ (bundled with Node) | frontend | `npm --version` |

Vite 8 refuses to run on Node versions older than 20.19. Vitest 5 officially asks for Node 22.12+; on Node 20 it prints an `EBADENGINE` warning but works.

## 2. Get the code

```bash
git clone https://github.com/ShaileshAtDure26/cslms.git
cd cslms/cslms            # the application lives in the cslms/ sub-folder
```

## 3. Backend setup

### 3.1 Install

```bash
cd backend
python -m venv .venv
.venv/Scripts/python -m pip install --upgrade pip
.venv/Scripts/pip install -e ".[dev]"          # app + test/lint tools
```

PowerShell: `.venv\Scripts\pip install -e ".[dev]"`. You don't need to activate the virtual environment if you call `.venv/Scripts/python` directly.

### 3.2 Environment variables

Settings are read from `CSLMS_*` environment variables, or from a `.env` file in the folder you start the process from. All of them are defined in `backend/app/core/config.py`.

| Variable | Required | Example / default | Notes |
|---|---|---|---|
| `CSLMS_ENVIRONMENT` | yes | `development` | `development` / `test` / `staging` / `production`. API docs (`/api/docs`) are off in production |
| `CSLMS_DATABASE_URL` | yes | `postgresql+asyncpg://cslms_app:<app-pw>@localhost:5434/cslms` | runtime role (row-level security applies) |
| `CSLMS_DATABASE_OWNER_URL` | yes | `postgresql+asyncpg://cslms_owner:<owner-pw>@localhost:5434/cslms` | used by migrations and the CLI |
| `CSLMS_JWT_SECRET` | yes | 48+ random characters | must be at least 32 characters |
| `CSLMS_DATA_ENCRYPTION_KEY` | yes | Fernet key | encrypts MFA seeds and webhook secrets |
| `CSLMS_VALKEY_URL` | no | `redis://localhost:6379/0` | blank = in-process rate limiting |
| `CSLMS_SMTP_HOST` / `CSLMS_SMTP_PORT` | no | `localhost` / `1025` (Mailpit) | blank host = e-mails recorded, not sent |
| `CSLMS_PORTAL_BASE_URL` | no | `http://localhost:5173` | used in e-mail links |
| `CSLMS_STORAGE_PATH` | no | `./var/storage` | attachment storage |
| `ANTHROPIC_API_KEY` | no | blank | only for the optional AI assistance |

Generate secrets:

```bash
.venv/Scripts/python -c "import secrets;print(secrets.token_urlsafe(48))"                       # JWT secret
.venv/Scripts/python -c "from cryptography.fernet import Fernet;print(Fernet.generate_key().decode())"  # encryption key
```

**Never commit a real `.env`.** All `.env` files are git-ignored; only `deploy/.env.example` is tracked.

### 3.3 Database setup

The database runs in Docker. Its first start runs `deploy/postgres/init/01-roles.sh`, which creates:
- the `cslms` database,
- the `cslms_owner` role (owns the schema, runs migrations),
- the `cslms_app` role (runtime; cannot bypass row-level security),
- the `pg_trgm` and `citext` extensions.

Create the Docker configuration once:

```bash
cd ../deploy
cp .env.example .env
```

Then edit `deploy/.env` and replace every `change-me` value. For local development, also set `CSLMS_ENVIRONMENT=development`. Use the secrets generated in §3.2.

Start PostgreSQL and Valkey, and apply all migrations:

```bash
docker compose --env-file .env -p cslms up -d db valkey
docker compose --env-file .env -p cslms run --rm migrate      # alembic upgrade head, as cslms_owner
```

`docker-compose.override.yml` publishes PostgreSQL on **`127.0.0.1:5434`** for your local API, DBeaver or psql. Valkey is not published, so leave `CSLMS_VALKEY_URL` blank for local development.

Now create `backend/.env` for the local API. Copy the two passwords and two secrets from `deploy/.env`:

```ini
CSLMS_ENVIRONMENT=development
CSLMS_DATABASE_URL=postgresql+asyncpg://cslms_app:<CSLMS_APP_PASSWORD>@localhost:5434/cslms
CSLMS_DATABASE_OWNER_URL=postgresql+asyncpg://cslms_owner:<CSLMS_OWNER_PASSWORD>@localhost:5434/cslms
CSLMS_JWT_SECRET=<same as deploy/.env>
CSLMS_DATA_ENCRYPTION_KEY=<same as deploy/.env>
CSLMS_PORTAL_BASE_URL=http://localhost:5173
```

Create the first organisation and admin (once), plus optional demo data:

```bash
cd ../backend
CSLMS_BOOTSTRAP_PASSWORD='<strong password>' .venv/Scripts/python -m app.cli bootstrap \
  --org-name "Your Company" --org-code VEND --admin-email admin@yourco.com --admin-name "Platform Admin"
CSLMS_DEMO_PASSWORD='<password>' .venv/Scripts/python -m app.cli seed-demo     # optional; refused in production
```

PowerShell: `$env:CSLMS_BOOTSTRAP_PASSWORD='...'; .venv\Scripts\python -m app.cli bootstrap ...`

### 3.4 Test database (for running the test suite)

The tests use their own throw-away PostgreSQL on port **5433**:

```bash
docker run -d --name cslms-test-pg -e POSTGRES_PASSWORD=postgres -p 5433:5432 postgres:16   # first time
docker start cslms-test-pg                                                                    # later sessions
cd backend
.venv/Scripts/python -m pytest -q                              # expect: 132 passed
.venv/Scripts/python -m ruff check app migrations tests        # expect: All checks passed!
```

Set `CSLMS_TEST_SUPERUSER_URL` to use a different PostgreSQL instance.

### 3.5 Start the backend (development)

Run these in two terminals, both in `backend/`:

```bash
.venv/Scripts/python -m uvicorn app.main:app --reload --port 8000     # API → http://127.0.0.1:8000/api/docs
.venv/Scripts/python -m app.worker                                     # background jobs (no port)
```

Check it: `curl http://127.0.0.1:8000/healthz/readiness` should return 200.

### 3.6 Start the backend (production)

In production the backend runs **only as containers** (§5, Path A). The image runs:

```
uvicorn app.main:app --host 0.0.0.0 --port 8000 --proxy-headers   (WEB_CONCURRENCY processes)
python -m app.worker
alembic upgrade head            (one-shot migrate job before each release)
```

With `CSLMS_ENVIRONMENT=production`, the API refuses to start with development secrets.

## 4. Frontend setup

### 4.1 Install

```bash
cd frontend
npm ci              # exact versions from package-lock.json (use `npm install` only to change dependencies)
```

### 4.2 Environment variables

**None.** The frontend has no build-time configuration and no `.env`. It calls the API on its own origin (`/api/...`):
- In development, `vite.config.ts` proxies `/api` and `/healthz` to `http://127.0.0.1:8000`.
- In production, nginx proxies them to the `api` container (`CSLMS_API_UPSTREAM`, default `api:8000`).

Branding (product name, portal title, welcome text) is configured at runtime in Workspace → Admin.

### 4.3 Development server

```bash
npm run dev         # http://localhost:5173/portal/  and  http://localhost:5173/workspace/
```

The backend API (§3.5) must be running on port 8000.

### 4.4 Checks and production build

```bash
npm run typecheck   # tsc --noEmit
npm test            # vitest run (16 tests)
npm run build       # type-check + vite build → dist/ (index.html, portal/, workspace/, assets/)
```

`dist/` is served by nginx in the `web` image. You don't deploy it by hand.

## 5. Running the complete project

### Path A: everything in Docker (production-like)

```bash
cd deploy
cp .env.example .env                 # first time only; fill in every secret (§3.3)
docker compose --env-file .env -p cslms up -d --build                 # add --profile dev for Mailpit (:8025)
docker compose --env-file .env -p cslms exec -e CSLMS_BOOTSTRAP_PASSWORD='<strong password>' api \
  python -m app.cli bootstrap --org-name "Your Company" --org-code VEND \
  --admin-email admin@yourco.com --admin-name "Platform Admin"        # first time only
docker compose --env-file .env -p cslms exec -e CSLMS_DEMO_PASSWORD='<password>' api python -m app.cli seed-demo  # optional
```

Open **http://localhost:8080/portal/** (customers) or **http://localhost:8080/workspace/** (staff).

Compose starts the services in this order automatically: `db` (healthy) → `migrate` (finishes) → `valkey` (healthy) → `api` + `worker` → `web`.

Stop: `docker compose -p cslms down`. Add `-v` only if you want to **delete all data**.

### Path B: local development (correct start order)

| # | What | Command | Folder |
|---|---|---|---|
| 1 | Docker Desktop running | (start the app) | |
| 2 | Database + Valkey | `docker compose --env-file .env -p cslms up -d db valkey` | `deploy/` |
| 3 | Migrations (after every pull that adds one) | `docker compose --env-file .env -p cslms run --rm migrate` | `deploy/` |
| 4 | API | `.venv/Scripts/python -m uvicorn app.main:app --reload --port 8000` | `backend/` |
| 5 | Worker | `.venv/Scripts/python -m app.worker` | `backend/` |
| 6 | Frontend | `npm run dev` | `frontend/` |
| 7 | Browser | http://localhost:5173/portal/ or /workspace/ | |

Optional extras: `docker compose --env-file .env -p cslms --profile dev up -d mailpit` gives a mail catcher at http://localhost:8025 (then set `CSLMS_SMTP_HOST=localhost`, `CSLMS_SMTP_PORT=1025` in `backend/.env`). The same `dev` profile also provides `mock-idp` (a test OpenID Connect provider on :8090) for trying SSO.

### Required services

| Service | Required? | Port (host) |
|---|---|---|
| PostgreSQL 16 | **yes** | 5434 (dev, via override) · 5433 (tests) |
| Valkey 8 | no in development (in-process fallback); yes in production | internal only |
| SMTP / Mailpit | no (e-mails are recorded but not sent) | 8025 UI |
| ClamAV | no (`CSLMS_ATTACHMENT_SCAN=none` by default) | |

## 6. Common errors and fixes

| Symptom | Cause | Fix |
|---|---|---|
| `pip install -e .` fails with *Multiple top-level packages discovered in flat-layout: ['app', 'migrations']* | Packaging configuration missing (fixed in Dec 2026, see RESTRUCTURING_REPORT.md) | Pull the latest `main`; `pyproject.toml` now has `[tool.setuptools.packages.find] include = ["app*"]` |
| `npm` prints *EBADENGINE* for vitest | Node 20 is older than vitest's declared 22.12 | Harmless on Node ≥ 20.19; upgrade to Node 22 LTS to silence it |
| Vite fails to start, *Vite requires Node.js version 20.19+* | Node too old | Install Node 22 LTS |
| `docker compose up` says *variable is not set* / *set in .env* | `deploy/.env` missing or incomplete | `cp .env.example .env` and fill in every value; always pass `--env-file .env` |
| Docker returns *500 Internal Server Error … dockerDesktopLinuxEngine* | Docker Desktop engine crashed | Quit and restart Docker Desktop (tray icon → Restart), then retry |
| Build fails with *failed to extract layer … EOF* | `api`, `worker` and `migrate` export the same image at once (Docker Desktop race) | `docker compose -p cslms build api` first, then `up -d` |
| *port is already allocated* on 8080 / 5434 / 5433 | Another program uses the port | Set `CSLMS_WEB_PORT` in `deploy/.env`, change the override port, or stop the other program |
| API exits with *CSLMS_JWT_SECRET must be at least 32 characters* | Secret too short | Generate one (§3.2) |
| API exits with *Development secrets must not be used in production* | `CSLMS_ENVIRONMENT=production` with default secrets | Set real `CSLMS_JWT_SECRET` and `CSLMS_DATA_ENCRYPTION_KEY` |
| API: *connection refused* to `localhost:5434` | Database container not running, or override file not used | Run step 2 of Path B from the `deploy/` folder (the override file is picked up automatically there) |
| API: *password authentication failed for user "cslms_app"* | `backend/.env` passwords don't match `deploy/.env`, or the DB volume was created with older passwords | Copy the passwords again; roles are created only on the **first** DB start, so if you changed them afterwards, run `docker compose -p cslms down -v` (deletes data) and start again |
| Tests: *connection refused* on 5433 | Test DB not started | `docker start cslms-test-pg` |
| Blank page at http://localhost:5173/ | The root page is only a chooser | Open `/portal/` or `/workspace/` |
| PowerShell: *running scripts is disabled* when activating the venv | Execution policy | Don't activate; call `.venv\Scripts\python` directly |
| Windows blocks a compiled `.pyd` (*Application Control policy*) | Company device policy | SQLAlchemy is pinned to 2.0.x for this reason; ask IT to allow the venv, or use Path A |
