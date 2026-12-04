"""Phase 8.5: Slack / Teams channels.

Revision ID: 0013
"""

from migrations.sqlfile import run_sql_file

revision = "0013"
down_revision = "0012"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file("0013_chat.sql")


def downgrade() -> None:
    raise NotImplementedError("one-way migration")
