"""Phase 8.2: SCIM 2.0 provisioning.

Revision ID: 0011
"""

from migrations.sqlfile import run_sql_file

revision = "0011"
down_revision = "0010"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file("0011_scim.sql")


def downgrade() -> None:
    raise NotImplementedError("one-way migration")
