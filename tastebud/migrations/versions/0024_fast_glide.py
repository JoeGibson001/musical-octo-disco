"""experimental fast scroll glide: the feed keeps moving and videos play while on screen

Revision ID: 0024
Revises: 0023
Create Date: 2026-12-09 18:00:00.000000
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0024"
down_revision = "0023"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("experiment_settings") as batch:
        batch.add_column(
            sa.Column("fast_glide", sa.Boolean(), nullable=False, server_default=sa.false())
        )


def downgrade() -> None:
    with op.batch_alter_table("experiment_settings") as batch:
        batch.drop_column("fast_glide")
