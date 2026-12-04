"""Phase 8.7: SAML 2.0.

Revision ID: 0015
"""

from migrations.sqlfile import run_sql_file

revision = "0015"
down_revision = "0014"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file("0015_saml.sql")


def downgrade() -> None:
    raise NotImplementedError("one-way migration")
