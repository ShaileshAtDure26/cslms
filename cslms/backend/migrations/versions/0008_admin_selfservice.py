"""Phase 5: account tokens, customer self-service RLS, system settings defaults.

Revision ID: 0008
"""

from migrations.sqlfile import run_sql_file

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file("0008_admin_selfservice.sql")


def downgrade() -> None:
    raise NotImplementedError("one-way migration")
