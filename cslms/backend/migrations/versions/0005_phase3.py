"""Phase 3: SCM correlation columns, link tenancy trigger.

Revision ID: 0005
"""

from migrations.sqlfile import run_sql_file

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file("0005_phase3.sql")


def downgrade() -> None:
    raise NotImplementedError("one-way migration")
