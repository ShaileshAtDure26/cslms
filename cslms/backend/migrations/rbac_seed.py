"""Idempotent RBAC catalogue seed shared by migrations (re-run whenever app.core.rbac changes)."""

import sqlalchemy as sa

from app.core.rbac import PERMISSIONS, ROLES


def seed(conn) -> None:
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
