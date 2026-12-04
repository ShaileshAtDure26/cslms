"""Phase 9.2: canned responses.

Revision ID: 0017
"""

from migrations.sqlfile import run_sql_file

revision = "0017"
down_revision = "0016"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file("0017_canned.sql")


def downgrade() -> None:
    raise NotImplementedError("one-way migration")
