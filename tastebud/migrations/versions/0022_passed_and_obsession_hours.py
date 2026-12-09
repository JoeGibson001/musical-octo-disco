"""views: scrolled past counts as seen; obsession mode lasts a set number of hours

Revision ID: 0022
Revises: 0021
Create Date: 2026-12-09 09:00:00.000000
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0022"
down_revision = "0021"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("views") as batch:
        batch.add_column(
            sa.Column("passed", sa.Boolean(), nullable=False, server_default=sa.false())
        )
    # Every view stored so far was a video that played on screen and was then scrolled
    # past (or watched long enough), so they all count as seen.
    op.execute("UPDATE views SET passed = 1")
    with op.batch_alter_table("experiment_settings") as batch:
        batch.add_column(
            sa.Column("obsession_hours", sa.Integer(), nullable=False, server_default="1")
        )


def downgrade() -> None:
    with op.batch_alter_table("experiment_settings") as batch:
        batch.drop_column("obsession_hours")
    with op.batch_alter_table("views") as batch:
        batch.drop_column("passed")
