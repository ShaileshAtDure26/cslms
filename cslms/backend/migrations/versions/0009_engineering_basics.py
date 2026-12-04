"""Phase 6: labels, backlog ranking, work logs.

Revision ID: 0009
"""

from alembic import op

from migrations.rbac_seed import seed
from migrations.sqlfile import run_sql_file

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file("0009_engineering_basics.sql")
    seed(op.get_bind())   # adds report.time


def downgrade() -> None:
    raise NotImplementedError("one-way migration")
