"""obsession mode: one creator until midnight

Revision ID: 0016
Revises: 0015
Create Date: 2026-12-08 00:30:00.000000
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0016"
down_revision = "0015"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("experiment_settings") as batch:
        batch.add_column(
            sa.Column(
                "obsession_enabled",
                sa.Boolean(),
                server_default=sa.false(),
                nullable=False,
            )
        )
        batch.add_column(
            sa.Column("obsession_every", sa.Integer(), server_default="5", nullable=False)
        )
        batch.add_column(sa.Column("obsession_creator_id", sa.Integer(), nullable=True))
        batch.add_column(sa.Column("obsession_until", sa.DateTime(), nullable=True))
        batch.add_column(
            sa.Column("obsession_depth", sa.Integer(), server_default="0", nullable=False)
        )
        batch.add_column(sa.Column("obsession_fetched_at", sa.DateTime(), nullable=True))
        batch.add_column(sa.Column("obsession_job_id", sa.Integer(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("experiment_settings") as batch:
        for name in (
            "obsession_job_id",
            "obsession_fetched_at",
            "obsession_depth",
            "obsession_until",
            "obsession_creator_id",
            "obsession_every",
            "obsession_enabled",
        ):
            batch.drop_column(name)
