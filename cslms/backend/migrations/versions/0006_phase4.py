"""Phase 4: API tokens, QA run lifecycle, release readiness evidence; RBAC re-seed.

Revision ID: 0006
"""

from alembic import op

from migrations.rbac_seed import seed
from migrations.sqlfile import run_sql_file

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file("0006_phase4.sql")
    seed(op.get_bind())


def downgrade() -> None:
    raise NotImplementedError("one-way migration")
