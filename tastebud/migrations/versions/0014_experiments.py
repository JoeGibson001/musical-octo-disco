"""experimental features: a switch per user and their settings

Revision ID: 0014
Revises: 0013
Create Date: 2026-12-07 22:00:00.000000
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0014"
down_revision = "0013"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("users") as batch:
        batch.add_column(
            sa.Column("experimental", sa.Boolean(), server_default=sa.false(), nullable=False)
        )
    op.create_table(
        "experiment_settings",
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("timed_enabled", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("timer_max_minutes", sa.Integer(), server_default="30", nullable=False),
        sa.Column("cooldown_minutes", sa.Integer(), server_default="60", nullable=False),
        sa.Column("timer_ends_at", sa.DateTime(), nullable=True),
        sa.Column("cooldown_ends_at", sa.DateTime(), nullable=True),
        sa.Column("shrink_enabled", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("shrink_rate", sa.Float(), server_default="1.0", nullable=False),
        sa.Column("shrink_restore_minutes", sa.Integer(), server_default="10", nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_experiment_settings_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("user_id", name=op.f("pk_experiment_settings")),
    )


def downgrade() -> None:
    op.drop_table("experiment_settings")
    with op.batch_alter_table("users") as batch:
        batch.drop_column("experimental")
