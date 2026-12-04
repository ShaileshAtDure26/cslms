"""Phase 8.1: single sign-on (OIDC).

Revision ID: 0010
"""

from migrations.sqlfile import run_sql_file

revision = "0010"
down_revision = "0009"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file("0010_sso.sql")


def downgrade() -> None:
    raise NotImplementedError("one-way migration")
