"""two tiers of admin: existing admins become super admins

Revision ID: 0013
Revises: 0012
Create Date: 2026-12-07 18:00:00.000000
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0013"
down_revision = "0012"
branch_labels = None
depends_on = None


def _users(check: str) -> sa.Table:
    """The users table as it is, with the given role check (SQLite can't alter a CHECK)."""
    return sa.Table(
        "users",
        sa.MetaData(),
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("username", sa.String(length=32), nullable=False),
        sa.Column("password_hash", sa.String(length=255), nullable=False),
        sa.Column("role", sa.String(length=16), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("last_login_at", sa.DateTime(), nullable=True),
        sa.CheckConstraint(check, name="ck_users_role"),
        sa.PrimaryKeyConstraint("id", name="pk_users"),
        sa.UniqueConstraint("username", name="uq_users_username"),
    )


# Migrations run without PRAGMA foreign_keys, so rebuilding users keeps sessions,
# verdicts and collections.
def upgrade() -> None:
    new = _users("role IN ('superadmin', 'admin', 'requester', 'user')")
    with op.batch_alter_table("users", copy_from=new, recreate="always"):
        pass
    op.execute("UPDATE users SET role = 'superadmin' WHERE role = 'admin'")


def downgrade() -> None:
    op.execute("UPDATE users SET role = 'admin' WHERE role = 'superadmin'")
    old = _users("role IN ('admin', 'requester', 'user')")
    with op.batch_alter_table("users", copy_from=old, recreate="always"):
        pass
