"""Phase 9.3: customer satisfaction.

Revision ID: 0018
"""

from migrations.sqlfile import run_sql_file

revision = "0018"
down_revision = "0017"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file("0018_csat.sql")


def downgrade() -> None:
    raise NotImplementedError("one-way migration")
