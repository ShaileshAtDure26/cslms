"""Row-Level Security policies and application-role privileges.

Revision ID: 0002
"""

from migrations.sqlfile import run_sql_file

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file("0002_security.sql")


def downgrade() -> None:
    raise NotImplementedError("Security policies are not removable by migration.")
