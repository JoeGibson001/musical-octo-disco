"""why a job ran (watch, follow, fetch, import, obsession) and who asked

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-08 12:00:00.000000
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("jobs") as batch:
        batch.add_column(sa.Column("origin", sa.String(16), nullable=True))
        batch.add_column(sa.Column("requested_by", sa.String(64), nullable=True))
    with op.batch_alter_table("watches") as batch:
        batch.add_column(sa.Column("origin", sa.String(16), server_default="watch", nullable=False))
    with op.batch_alter_table("downloads") as batch:
        batch.add_column(
            sa.Column("origin_sent", sa.Boolean(), server_default=sa.false(), nullable=False)
        )


def downgrade() -> None:
    with op.batch_alter_table("downloads") as batch:
        batch.drop_column("origin_sent")
    with op.batch_alter_table("watches") as batch:
        batch.drop_column("origin")
    with op.batch_alter_table("jobs") as batch:
        batch.drop_column("requested_by")
        batch.drop_column("origin")
