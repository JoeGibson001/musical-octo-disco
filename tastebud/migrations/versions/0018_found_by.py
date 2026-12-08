"""which import job found each video, and why it ran (watch, follow, fetch, import)

Revision ID: 0018
Revises: 0017
Create Date: 2026-12-08 12:00:00.000000
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0018"
down_revision = "0017"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("videos") as batch:
        batch.add_column(sa.Column("found_job_id", sa.Integer(), nullable=True))
        batch.add_column(sa.Column("found_kind", sa.String(16), nullable=True))
        batch.add_column(sa.Column("found_label", sa.String(1024), nullable=True))
        batch.add_column(sa.Column("found_by_user", sa.String(64), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("videos") as batch:
        for column in ("found_by_user", "found_label", "found_kind", "found_job_id"):
            batch.drop_column(column)
