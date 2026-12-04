"""Phase 2: webhook delivery log, notification read policy.

Revision ID: 0004
"""

from migrations.sqlfile import run_sql_file

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file("0004_phase2.sql")


def downgrade() -> None:
    raise NotImplementedError("one-way migration")
