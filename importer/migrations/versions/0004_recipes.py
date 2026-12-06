"""recipes: media on jobs, watches and downloads; platform on jobs

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-06 20:00:00.000000
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    for table in ("jobs", "watches", "downloads"):
        with op.batch_alter_table(table) as batch:
            batch.add_column(
                sa.Column("media", sa.String(16), server_default="video", nullable=False)
            )
    with op.batch_alter_table("jobs") as batch:
        batch.add_column(sa.Column("platform", sa.String(64), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("jobs") as batch:
        batch.drop_column("platform")
    for table in ("jobs", "watches", "downloads"):
        with op.batch_alter_table(table) as batch:
            batch.drop_column("media")
