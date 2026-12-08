"""follow creators, and a built-in Following mood for every user

Revision ID: 0019
Revises: 0018
Create Date: 2026-12-08 14:00:00.000000
"""

from __future__ import annotations

from datetime import UTC, datetime

import sqlalchemy as sa
from alembic import op

revision = "0019"
down_revision = "0018"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "follows",
        sa.Column(
            "user_id",
            sa.Integer(),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column(
            "creator_id",
            sa.Integer(),
            sa.ForeignKey("creators.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("created_at", sa.DateTime(), nullable=False),
    )
    op.create_index("ix_follows_creator_id", "follows", ["creator_id"])
    with op.batch_alter_table("moods") as batch:
        batch.add_column(sa.Column("kind", sa.String(16), nullable=False, server_default="custom"))

    # Every user gets the Following mood, first in their list. Someone who already has
    # a mood called Following keeps it, and the new one is "Followed creators".
    bind = op.get_bind()
    now = datetime.now(UTC).strftime("%Y-%m-%d %H:%M:%S.%f")
    for (user_id,) in bind.execute(sa.text("SELECT id FROM users")).all():
        names = {
            name.lower()
            for (name,) in bind.execute(
                sa.text("SELECT name FROM moods WHERE user_id = :u"), {"u": user_id}
            )
        }
        first = bind.execute(
            sa.text("SELECT MIN(sort_order) FROM moods WHERE user_id = :u"), {"u": user_id}
        ).scalar()
        bind.execute(
            sa.text(
                "INSERT INTO moods (user_id, name, icon, kind, sort_order, new_only, created_at)"
                " VALUES (:u, :name, '', 'following', :order, 0, :now)"
            ),
            {
                "u": user_id,
                "name": "Followed creators" if "following" in names else "Following",
                "order": (first if first is not None else 1) - 1,
                "now": now,
            },
        )


def downgrade() -> None:
    op.execute("DELETE FROM moods WHERE kind = 'following'")
    with op.batch_alter_table("moods") as batch:
        batch.drop_column("kind")
    op.drop_index("ix_follows_creator_id", "follows")
    op.drop_table("follows")
