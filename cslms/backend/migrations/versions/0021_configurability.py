"""Phase 7: custom fields and project workflow rules.

Revision ID: 0021
"""

from migrations.sqlfile import run_sql_file

revision = "0021"
down_revision = "0020"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file("0021_configurability.sql")


def downgrade() -> None:
    raise NotImplementedError("one-way migration")
