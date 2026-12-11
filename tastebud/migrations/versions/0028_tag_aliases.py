"""tag aliases: names merged into a tag, so later imports with them get that tag

Revision ID: 0028
Revises: 0027
Create Date: 2026-12-11 17:00:00.000000
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0028"
down_revision = "0027"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "tag_aliases",
        sa.Column("name", sa.String(length=100), primary_key=True),
        sa.Column(
            "tag_id",
            sa.Integer(),
            sa.ForeignKey("tags.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("created_at", sa.DateTime(), nullable=False),
    )
    op.create_index("ix_tag_aliases_tag_id", "tag_aliases", ["tag_id"])


def downgrade() -> None:
    op.drop_index("ix_tag_aliases_tag_id", table_name="tag_aliases")
    op.drop_table("tag_aliases")
