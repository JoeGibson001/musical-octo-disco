"""moods can be exclusionary: everything except their creators and tags

Revision ID: 0020
Revises: 0019
Create Date: 2026-12-08 16:00:00.000000
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0020"
down_revision = "0019"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("moods") as batch:
        batch.add_column(sa.Column("mode", sa.String(8), nullable=False, server_default="include"))


def downgrade() -> None:
    with op.batch_alter_table("moods") as batch:
        batch.drop_column("mode")
