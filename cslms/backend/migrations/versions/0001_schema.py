"""Complete physical schema for all modules.

Revision ID: 0001
"""

from migrations.sqlfile import run_sql_file

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file("0001_schema.sql")


def downgrade() -> None:
    raise NotImplementedError("Initial schema is one-way; restore from backup instead.")
