"""Phase 9.5: e-mail-to-ticket.

Revision ID: 0020
"""

from migrations.sqlfile import run_sql_file

revision = "0020"
down_revision = "0019"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file("0020_inbound_mail.sql")


def downgrade() -> None:
    raise NotImplementedError("one-way migration")
