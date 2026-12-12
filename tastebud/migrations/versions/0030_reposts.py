"""reposts: videos.fingerprint and videos.repost_group

Revision ID: 0030
Revises: 0029
Create Date: 2026-12-12 10:00:00.000000
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0030"
down_revision = "0029"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("videos") as batch:
        batch.add_column(sa.Column("fingerprint", sa.String(length=64), nullable=True))
        batch.add_column(sa.Column("repost_group", sa.Integer(), nullable=True))
        batch.create_index("ix_videos_repost_group", ["repost_group"])


def downgrade() -> None:
    with op.batch_alter_table("videos") as batch:
        batch.drop_index("ix_videos_repost_group")
        batch.drop_column("repost_group")
        batch.drop_column("fingerprint")
