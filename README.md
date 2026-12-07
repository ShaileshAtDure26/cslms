# CSLMS: Customer and Software Lifecycle Management System

Self-hosted platform for customer intake, triage, requirements, change control, agile delivery, QA and releases, with strict multi-tenant isolation.

## Where to start

| You want to… | Read |
|---|---|
| Run it | [cslms/STARTUP_GUIDE.md](cslms/STARTUP_GUIDE.md) |
| Understand how it is built | [cslms/ARCHITECTURE.md](cslms/ARCHITECTURE.md) |
| Understand the business processes and request flows | [cslms/PROJECT_PROCESS.md](cslms/PROJECT_PROCESS.md) |
| Extend it (recipes, rules) | [cslms/docs/09-developer-guide.md](cslms/docs/09-developer-guide.md) |
| Run operations (backup, restore, Helm) | [cslms/README.md](cslms/README.md) |
| See what the Dec 2026 clean-up changed | [cslms/RESTRUCTURING_REPORT.md](cslms/RESTRUCTURING_REPORT.md) |

## Run it locally

These steps run the whole app (database, API, background worker and web pages) in Docker on one computer. Run the commands in **Git Bash** (or any terminal) from the repository folder. For writing code with hot reload instead, see [cslms/STARTUP_GUIDE.md](cslms/STARTUP_GUIDE.md) (Path B).

### What you need

- **Docker Desktop**, running. The whale icon in the system tray should say *Engine running*.
- About **10 GB free** on the drive that holds Docker's data. Check it under Docker Desktop → Settings → Resources → Advanced → *Disk image location*. If that drive fills up, Docker stops working.
- **Git**, to get the code.

### First time only

**1. Get the code and go to the deploy folder**

```bash
git clone https://github.com/ShaileshAtDure26/cslms.git
cd cslms/cslms/deploy
```

**2. Create your local settings file**

```bash
cp .env.example .env
```

Open `deploy/.env` in an editor and replace every `change-me` value with a random value. You can generate one with:

```bash
python -c "import secrets;print(secrets.token_urlsafe(32))"
```

For `CSLMS_DATA_ENCRYPTION_KEY`, the value must be a special encryption key (a Fernet key), so generate it with this command instead:

```bash
python -c "from cryptography.fernet import Fernet;print(Fernet.generate_key().decode())"
```

If that fails with an import error, run `pip install cryptography` and try again.

`.env` holds your passwords. It's ignored by git, so it's never uploaded to GitHub. Don't share it.

**3. Build and start the app.** The first build takes a few minutes.

```bash
docker compose --env-file .env -p cslms up -d --build
```

**4. Create the first admin account**

Run this once. Replace `<your password>` with your own; it needs at least 12 characters.

```bash
docker compose --env-file .env -p cslms exec -e CSLMS_BOOTSTRAP_PASSWORD='<your password>' api \
  python -m app.cli bootstrap --org-name "Dure Technologies" --org-code VEND \
  --admin-email admin@demo.example.com --admin-name "Platform Admin"
```

**5. Add demo data (optional)**

This adds demo customers, staff users, projects and SLA policies. All demo users get the password you give here.

```bash
docker compose --env-file .env -p cslms exec -e CSLMS_DEMO_PASSWORD='<your password>' api python -m app.cli seed-demo
```

### Every day

```bash
cd cslms/cslms/deploy
docker compose --env-file .env -p cslms up -d       # start the app (no rebuild)
docker compose -p cslms ps                          # check status: all services should be "Up", most "(healthy)"
docker compose -p cslms down                        # stop the app (your data is kept)
```

After pulling new code from GitHub, start with `--build` so the changes are included:

```bash
docker compose --env-file .env -p cslms up -d --build
```

### Open the app

| For | URL | Example sign-in (after step 5) |
|---|---|---|
| Staff | http://localhost:8080/workspace/ | `admin@demo.example.com`, `agent@demo.example.com`, `director@demo.example.com` |
| Customers | http://localhost:8080/portal/ | `alice@demo.example.com`, `andy@demo.example.com` |
| API documentation | http://localhost:8080/api/docs | |

The password is the one you chose in steps 4 and 5.

### Connect a database viewer (DBeaver, pgAdmin …)

The app must be running.

| Setting | Value |
|---|---|
| Type | PostgreSQL |
| Host / Port | `localhost` / `5434` |
| Database | `cslms` |
| Username | `cslms_owner` |
| Password | the `CSLMS_OWNER_PASSWORD` value in `deploy/.env` |

`cslms_owner` sees all data and can change it, so take care with edits. The other login, `cslms_app`, is what the app uses. With it, the database's row-level security hides almost every row, so the tables look empty.

DBeaver may report an error about the timezone `Asia/Calcutta`. If it does, add `-Duser.timezone=Asia/Kolkata` as the last line of `dbeaver.ini` and restart DBeaver.

### Something's wrong?

| Problem | Fix |
|---|---|
| `docker` says *unable to start* or *500 Internal Server Error* | Restart Docker Desktop. If that doesn't help, check free disk space on Docker's drive (see *What you need*) |
| A page doesn't load | Run `docker compose -p cslms ps`. If a service isn't *Up*, look at its log with `docker compose -p cslms logs api` (or `web`, `worker`, `db`) |
| *port is already allocated* | Another program is using port 8080 or 5434. Close it, or set `CSLMS_WEB_PORT=8081` in `.env` and use that port instead |
| Forgot the password / want a clean start | `docker compose -p cslms down -v` **deletes all CSLMS data**. Then repeat steps 3–5 |

More fixes are in [cslms/STARTUP_GUIDE.md §6](cslms/STARTUP_GUIDE.md).

## Repository layout

```
cslms/                  the application: backend/ (FastAPI), frontend/ (React), deploy/ (Compose, Helm), docs/
docs/phase-0-design/    original Phase 0 design pack (historical; the Django proposal was superseded by FastAPI)
docs/specs/             functional scope document and master development prompt (.docx)
```
