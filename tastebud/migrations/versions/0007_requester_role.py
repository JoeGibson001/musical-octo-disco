"""requester role

Revision ID: 0007
Revises: 0006
Create Date: 2026-12-06 12:00:00.000000
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0007"
down_revision = "0006"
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
    new = _users("role IN ('admin', 'requester', 'user')")
    with op.batch_alter_table("users", copy_from=new, recreate="always"):
        pass


def downgrade() -> None:
    op.execute("UPDATE users SET role = 'user' WHERE role = 'requester'")
    old = _users("role IN ('admin', 'user')")
    with op.batch_alter_table("users", copy_from=old, recreate="always"):
        pass
