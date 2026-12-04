"""Phase 8.6: import from CSV / Jira.

Revision ID: 0014
"""

from migrations.sqlfile import run_sql_file

revision = "0014"
down_revision = "0013"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file("0014_import.sql")


def downgrade() -> None:
    raise NotImplementedError("one-way migration")
