"""Phase 9.1: notification preferences.

Revision ID: 0016
"""

from migrations.sqlfile import run_sql_file

revision = "0016"
down_revision = "0015"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file("0016_notification_prefs.sql")


def downgrade() -> None:
    raise NotImplementedError("one-way migration")
