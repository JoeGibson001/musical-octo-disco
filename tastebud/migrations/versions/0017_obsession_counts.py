"""obsession mode history: how many times each creator was picked

Revision ID: 0017
Revises: 0016
Create Date: 2026-12-08 09:00:00.000000
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0017"
down_revision = "0016"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "obsession_counts",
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
        sa.Column("times", sa.Integer(), server_default="0", nullable=False),
        sa.Column("last_at", sa.DateTime(), nullable=False),
    )
    op.create_index("ix_obsession_counts_creator_id", "obsession_counts", ["creator_id"])
    # An obsession picked before this (today's, or the last one) counts once.
    op.execute(
        "INSERT INTO obsession_counts (user_id, creator_id, times, last_at) "
        "SELECT e.user_id, e.obsession_creator_id, 1, "
        "COALESCE(e.obsession_fetched_at, e.updated_at) "
        "FROM experiment_settings e JOIN creators c ON c.id = e.obsession_creator_id "
        "WHERE e.obsession_creator_id IS NOT NULL"
    )


def downgrade() -> None:
    op.drop_index("ix_obsession_counts_creator_id", table_name="obsession_counts")
    op.drop_table("obsession_counts")
