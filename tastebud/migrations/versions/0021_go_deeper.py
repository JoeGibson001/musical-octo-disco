"""experimental Go deeper: a mood held back at first, then let in more and more

Revision ID: 0021
Revises: 0020
Create Date: 2026-12-08 18:00:00.000000
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0021"
down_revision = "0020"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("experiment_settings") as batch:
        batch.add_column(
            sa.Column("deeper_enabled", sa.Boolean(), nullable=False, server_default=sa.false())
        )
        batch.add_column(
            sa.Column("deeper_minutes", sa.Integer(), nullable=False, server_default="30")
        )
        batch.add_column(sa.Column("deeper_mood_id", sa.Integer(), nullable=True))
        batch.add_column(sa.Column("deeper_started_at", sa.DateTime(), nullable=True))
        batch.add_column(sa.Column("deeper_seen_at", sa.DateTime(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("experiment_settings") as batch:
        for column in (
            "deeper_seen_at",
            "deeper_started_at",
            "deeper_mood_id",
            "deeper_minutes",
            "deeper_enabled",
        ):
            batch.drop_column(column)
