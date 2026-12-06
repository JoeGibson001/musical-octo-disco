"""linked accounts and link invite codes

Revision ID: 0011
Revises: 0010
Create Date: 2026-12-07 10:00:00.000000
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0011"
down_revision = "0010"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "account_links",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("user_a_id", sa.Integer(), nullable=False),
        sa.Column("user_b_id", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("a_seen_at", sa.DateTime(), nullable=False),
        sa.Column("b_seen_at", sa.DateTime(), nullable=False),
        sa.CheckConstraint("user_a_id < user_b_id", name=op.f("ck_account_links_ordered")),
        sa.ForeignKeyConstraint(
            ["user_a_id"],
            ["users.id"],
            name=op.f("fk_account_links_user_a_id_users"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["user_b_id"],
            ["users.id"],
            name=op.f("fk_account_links_user_b_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_account_links")),
        sa.UniqueConstraint("user_a_id", "user_b_id", name=op.f("uq_account_links_user_a_id")),
    )
    with op.batch_alter_table("account_links", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_account_links_user_a_id"), ["user_a_id"], unique=False)
        batch_op.create_index(batch_op.f("ix_account_links_user_b_id"), ["user_b_id"], unique=False)

    op.create_table(
        "link_invites",
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("code_hash", sa.String(length=64), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("expires_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_link_invites_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("user_id", name=op.f("pk_link_invites")),
        sa.UniqueConstraint("code_hash", name=op.f("uq_link_invites_code_hash")),
    )


def downgrade() -> None:
    op.drop_table("link_invites")
    with op.batch_alter_table("account_links", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_account_links_user_b_id"))
        batch_op.drop_index(batch_op.f("ix_account_links_user_a_id"))
    op.drop_table("account_links")
