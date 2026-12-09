"""experimental fast scroll: a short clip from the middle of each video, then the next

Revision ID: 0023
Revises: 0022
Create Date: 2026-12-09 12:00:00.000000
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0023"
down_revision = "0022"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("experiment_settings") as batch:
        batch.add_column(
            sa.Column("fast_enabled", sa.Boolean(), nullable=False, server_default=sa.false())
        )
        batch.add_column(
            sa.Column("fast_seconds", sa.Integer(), nullable=False, server_default="1")
        )


def downgrade() -> None:
    with op.batch_alter_table("experiment_settings") as batch:
        batch.drop_column("fast_seconds")
        batch.drop_column("fast_enabled")
