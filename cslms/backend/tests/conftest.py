"""Integration test harness.

Creates a fresh database ``cslms_test`` plus the owner/app roles on the server
given by ``CSLMS_TEST_SUPERUSER_URL`` (default: the docker container on 5433),
migrates it as the OWNER, then runs the API as the non-owner APP role — so
RLS is genuinely exercised. Fixture data is inserted as the owner.
"""

from __future__ import annotations

import asyncio
import os
import subprocess
import sys
import uuid
from dataclasses import dataclass, field
from pathlib import Path

import asyncpg
import pytest

SUPER_URL = os.environ.get("CSLMS_TEST_SUPERUSER_URL", "postgresql://postgres:postgres@localhost:5433/postgres")
HOSTPART = SUPER_URL.split("@", 1)[1].rsplit("/", 1)[0]
DB = "cslms_test"
OWNER_DSN = f"postgresql://cslms_owner:owner_test_pw@{HOSTPART}/{DB}"
APP_DSN = f"postgresql://cslms_app:app_test_pw@{HOSTPART}/{DB}"

os.environ["CSLMS_ENVIRONMENT"] = "test"
os.environ["CSLMS_DATABASE_URL"] = APP_DSN.replace("postgresql://", "postgresql+asyncpg://")
os.environ["CSLMS_DATABASE_OWNER_URL"] = OWNER_DSN.replace("postgresql://", "postgresql+asyncpg://")
os.environ["CSLMS_DB_POOL_SIZE"] = "5"
import tempfile  # noqa: E402

os.environ["CSLMS_STORAGE_PATH"] = tempfile.mkdtemp(prefix="cslms-test-storage-")
os.environ["CSLMS_SMTP_HOST"] = ""
os.environ["CSLMS_LOGIN_RATE_PER_MINUTE"] = "1000"   # dedicated test lowers it

BACKEND = Path(__file__).resolve().parent.parent
PASSWORD = "Correct-Horse-42"


async def _prepare_database() -> None:
    su = await asyncpg.connect(SUPER_URL)
    try:
        await su.execute(f"DROP DATABASE IF EXISTS {DB} WITH (FORCE)")
        for role, pw, extra in (("cslms_owner", "owner_test_pw", "NOSUPERUSER"),
                                ("cslms_app", "app_test_pw", "NOSUPERUSER NOBYPASSRLS")):
            exists = await su.fetchval("SELECT 1 FROM pg_roles WHERE rolname = $1", role)
            verb = "ALTER" if exists else "CREATE"
            await su.execute(f"{verb} ROLE {role} LOGIN PASSWORD '{pw}' {extra}")
        await su.execute(f"CREATE DATABASE {DB} OWNER cslms_owner")
    finally:
        await su.close()
    su_db = await asyncpg.connect(SUPER_URL.rsplit("/", 1)[0] + f"/{DB}")
    try:  # extensions need superuser on stock PostgreSQL
        await su_db.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm; CREATE EXTENSION IF NOT EXISTS citext;"
                            "ALTER SCHEMA public OWNER TO cslms_owner;")
    finally:
        await su_db.close()


def _migrate() -> None:
    env = {**os.environ, "PYTHONPATH": str(BACKEND)}
    r = subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"], cwd=BACKEND, env=env,
                       capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError(f"migration failed:\n{r.stdout}\n{r.stderr}")


@dataclass
class World:
    internal_org: uuid.UUID = field(default_factory=uuid.uuid4)
    org_a: uuid.UUID = field(default_factory=uuid.uuid4)
    org_b: uuid.UUID = field(default_factory=uuid.uuid4)
    project: uuid.UUID = field(default_factory=uuid.uuid4)
    qa_env: uuid.UUID = field(default_factory=uuid.uuid4)
    users: dict[str, uuid.UUID] = field(default_factory=dict)


STAFF = ["admin", "agent", "manager_support", "architect", "dev", "dev2", "qa", "ccb", "director", "relmgr",
         "auditor", "scoped_agent", "lead", "ccb2"]
ROLE_OF = {"admin": "system_admin", "agent": "support_agent", "manager_support": "support_manager",
           "architect": "solution_architect", "dev": "software_engineer", "dev2": "software_engineer",
           "qa": "qa_engineer", "ccb": "ccb_approver", "director": "engineering_director",
           "relmgr": "release_manager", "auditor": "auditor", "lead": "engineering_lead", "ccb2": "ccb_approver"}


async def _seed(w: World) -> None:
    from app.core.security import hash_password
    pw = hash_password(PASSWORD)
    c = await asyncpg.connect(OWNER_DSN)
    try:
        await c.execute("""INSERT INTO organizations (id, name, short_code, kind) VALUES
            ($1, 'Vendor Inc', 'VEND', 'internal'), ($2, 'Acme Corp', 'ACME', 'customer'),
            ($3, 'Globex Ltd', 'GLBX', 'customer')""", w.internal_org, w.org_a, w.org_b)
        await c.execute("INSERT INTO projects (id, organization_id, key, name) VALUES ($1, $2, 'CORE', 'Core Platform')",
                        w.project, w.internal_org)
        await c.execute("INSERT INTO project_customers (project_id, organization_id) VALUES ($1,$2),($1,$3)",
                        w.project, w.org_a, w.org_b)
        await c.execute("INSERT INTO environments (id, project_id, name, kind) VALUES ($1, $2, 'qa-1', 'qa')",
                        w.qa_env, w.project)

        async def mk(name: str, org: uuid.UUID, kind: str) -> uuid.UUID:
            uid = uuid.uuid4()
            await c.execute("INSERT INTO users (id, organization_id, email, display_name, kind, password_hash) "
                            "VALUES ($1,$2,$3,$4,$5::principal_kind,$6)", uid, org, f"{name}@test.local",
                            name.title(), kind, pw)
            w.users[name] = uid
            return uid

        for name in STAFF:
            uid = await mk(name, w.internal_org, "staff")
            if name == "scoped_agent":   # agent restricted to Globex only
                await c.execute("INSERT INTO user_roles (user_id, role_code, scope_type, scope_id) "
                                "VALUES ($1, 'support_agent', 'organization', $2)", uid, w.org_b)
            else:
                await c.execute("INSERT INTO user_roles (user_id, role_code, scope_type) VALUES ($1,$2,'global')",
                                uid, ROLE_OF[name])
        for name, org, role in (("alice", w.org_a, "customer_user"), ("amy", w.org_a, "customer_user"),
                                ("andy_mgr", w.org_a, "customer_manager"), ("bob", w.org_b, "customer_user"),
                                ("bea_mgr", w.org_b, "customer_manager")):
            uid = await mk(name, org, "customer")
            await c.execute("INSERT INTO user_roles (user_id, role_code, scope_type, scope_id) "
                            "VALUES ($1,$2,'organization',$3)", uid, role, org)
    finally:
        await c.close()


@pytest.fixture(scope="session")
async def world() -> World:
    await _prepare_database()
    await asyncio.to_thread(_migrate)
    w = World()
    await _seed(w)
    return w


@pytest.fixture(scope="session")
async def client(world):
    import httpx

    from app.core.db import dispose_engine
    from app.main import create_app
    app = create_app()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as cl:
        yield cl
    await dispose_engine()


@pytest.fixture(scope="session")
async def tokens(client, world) -> dict[str, str]:
    out: dict[str, str] = {}
    for name in world.users:
        r = await client.post("/api/v1/auth/login", json={"email": f"{name}@test.local", "password": PASSWORD})
        assert r.status_code == 200, (name, r.text)
        out[name] = r.json()["access_token"]
    return out


@pytest.fixture(scope="session")
def h(tokens):
    def headers(name: str) -> dict[str, str]:
        return {"Authorization": f"Bearer {tokens[name]}"}
    return headers


@pytest.fixture
async def owner():
    c = await asyncpg.connect(OWNER_DSN)
    yield c
    await c.close()


@pytest.fixture
async def app_conn():
    c = await asyncpg.connect(APP_DSN)
    yield c
    await c.close()
