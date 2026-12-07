"""more experiments: fading colour, cook one, daily allowance, growing friction

Revision ID: 0015
Revises: 0014
Create Date: 2026-12-07 23:30:00.000000
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0015"
down_revision = "0014"
branch_labels = None
depends_on = None

COLUMNS = (
    ("fade_enabled", sa.Boolean(), sa.false()),
    ("fade_rate", sa.Float(), "2.0"),
    ("fade_restore_minutes", sa.Integer(), "10"),
    ("cook_enabled", sa.Boolean(), sa.false()),
    ("cook_every", sa.Integer(), "5"),
    ("allowance_enabled", sa.Boolean(), sa.false()),
    ("allowance_daily", sa.Integer(), "40"),
    ("friction_enabled", sa.Boolean(), sa.false()),
    ("friction_after", sa.Integer(), "20"),
    ("friction_step", sa.Float(), "0.5"),
)


def upgrade() -> None:
    with op.batch_alter_table("experiment_settings") as batch:
        for name, kind, default in COLUMNS:
            batch.add_column(sa.Column(name, kind, server_default=default, nullable=False))
    with op.batch_alter_table("views") as batch:
        batch.add_column(sa.Column("first_viewed_at", sa.DateTime(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("views") as batch:
        batch.drop_column("first_viewed_at")
    with op.batch_alter_table("experiment_settings") as batch:
        for name, _kind, _default in reversed(COLUMNS):
            batch.drop_column(name)
