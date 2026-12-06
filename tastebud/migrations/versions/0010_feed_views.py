"""collection and mood feed sort and new-only switch

Revision ID: 0010
Revises: 0009
Create Date: 2026-12-06 22:00:00.000000
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0010"
down_revision = "0009"
branch_labels = None
depends_on = None


def upgrade() -> None:
    for table in ("collections", "moods"):
        with op.batch_alter_table(table) as batch:
            batch.add_column(sa.Column("feed_sort", sa.String(length=16), nullable=True))
            batch.add_column(
                sa.Column("new_only", sa.Boolean(), server_default=sa.false(), nullable=False)
            )


def downgrade() -> None:
    for table in ("collections", "moods"):
        with op.batch_alter_table(table) as batch:
            batch.drop_column("new_only")
            batch.drop_column("feed_sort")
