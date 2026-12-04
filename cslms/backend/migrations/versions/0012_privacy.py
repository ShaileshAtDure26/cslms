"""Phase 8.4: erasure, legal hold, retention.

Revision ID: 0012
"""

from migrations.sqlfile import run_sql_file

revision = "0012"
down_revision = "0011"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file("0012_privacy.sql")


def downgrade() -> None:
    raise NotImplementedError("one-way migration")
