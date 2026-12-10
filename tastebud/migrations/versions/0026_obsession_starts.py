"""obsession starts: when each obsession began, for the Stats screen

Revision ID: 0026
Revises: 0025
Create Date: 2026-12-11 12:00:00.000000
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0026"
down_revision = "0025"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "obsession_starts",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "user_id",
            sa.Integer(),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "creator_id",
            sa.Integer(),
            sa.ForeignKey("creators.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("started_at", sa.DateTime(), nullable=False),
    )
    op.create_index("ix_obsession_starts_user_id", "obsession_starts", ["user_id"])
    op.create_index("ix_obsession_starts_creator_id", "obsession_starts", ["creator_id"])
    op.create_index("ix_obsession_starts_started_at", "obsession_starts", ["started_at"])


def downgrade() -> None:
    op.drop_table("obsession_starts")
