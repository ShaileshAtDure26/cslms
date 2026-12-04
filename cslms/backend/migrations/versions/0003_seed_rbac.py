"""Seed roles/permissions from app.core.rbac (idempotent; re-run on catalog change).

Revision ID: 0003
"""

import sqlalchemy as sa
from alembic import op

from app.core.rbac import PERMISSIONS, ROLES

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    conn = op.get_bind()
    for code, desc in PERMISSIONS.items():
        conn.execute(sa.text("INSERT INTO permissions (code, description) VALUES (:c, :d) "
                             "ON CONFLICT (code) DO UPDATE SET description = EXCLUDED.description"),
                     {"c": code, "d": desc})
    for r in ROLES.values():
        conn.execute(sa.text("INSERT INTO roles (code, name, principal_kind, description) "
                             "VALUES (:c, :n, CAST(:k AS principal_kind), :d) ON CONFLICT (code) DO UPDATE "
                             "SET name = EXCLUDED.name, description = EXCLUDED.description"),
                     {"c": r.code, "n": r.name, "k": r.principal_kind, "d": r.description})
        conn.execute(sa.text("DELETE FROM role_permissions WHERE role_code = :c"), {"c": r.code})
        for perm in sorted(r.permissions):
            conn.execute(sa.text("INSERT INTO role_permissions (role_code, permission_code) VALUES (:r, :p)"),
                         {"r": r.code, "p": perm})
    # Default business calendar (Mon-Fri 09:00-17:00 UTC) used by the SLA engine (Phase 2).
    conn.execute(sa.text("""
        INSERT INTO business_calendars (name, timezone, working_hours) VALUES ('Default (Mon-Fri 9-17 UTC)', 'UTC',
          '{"mon":[["09:00","17:00"]],"tue":[["09:00","17:00"]],"wed":[["09:00","17:00"]],
            "thu":[["09:00","17:00"]],"fri":[["09:00","17:00"]],"sat":[],"sun":[]}'::jsonb)
        ON CONFLICT (name) DO NOTHING"""))


def downgrade() -> None:
    op.execute("DELETE FROM role_permissions; DELETE FROM roles; DELETE FROM permissions;")
