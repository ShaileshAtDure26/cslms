"""Execute a multi-statement SQL file inside the current migration transaction."""

from pathlib import Path

import sqlalchemy as sa
from alembic import op

SQL_DIR = Path(__file__).resolve().parent / "sql"


def run_sql_file(name: str) -> None:
    conn = op.get_bind()
    conn.execute(sa.text("SELECT 1"))  # ensure the driver-level transaction has begun
    dbapi = conn.connection.dbapi_connection  # SQLAlchemy asyncpg adapter
    # asyncpg's simple-query protocol accepts many statements in one call.
    dbapi.await_(dbapi.driver_connection.execute((SQL_DIR / name).read_text(encoding="utf-8")))
