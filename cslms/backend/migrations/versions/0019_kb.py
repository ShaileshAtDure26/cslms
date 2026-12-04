"""Phase 9.4: knowledge base.

Revision ID: 0019
"""

from migrations.sqlfile import run_sql_file

revision = "0019"
down_revision = "0018"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file("0019_kb.sql")


def downgrade() -> None:
    raise NotImplementedError("one-way migration")
