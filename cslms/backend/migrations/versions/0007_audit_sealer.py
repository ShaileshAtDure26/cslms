"""Asynchronous audit chain sealing (removes the global write lock found in load testing).

Revision ID: 0007
"""

from migrations.sqlfile import run_sql_file

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file("0007_audit_sealer.sql")


def downgrade() -> None:
    raise NotImplementedError("one-way migration")
