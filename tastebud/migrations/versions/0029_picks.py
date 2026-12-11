"""picks: Movies and TV (Jellyfin) and Date ideas, with their verdicts, date areas,
homes, trips and research runs; Jellyfin settings on sources; app settings

Revision ID: 0029
Revises: 0028
Create Date: 2026-12-11 19:00:00.000000
"""

from __future__ import annotations

from datetime import UTC, datetime

import sqlalchemy as sa
from alembic import op

revision = "0029"
down_revision = "0028"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("sources") as batch:
        batch.add_column(sa.Column("link_url", sa.String(length=255), nullable=True))
        batch.add_column(sa.Column("api_key", sa.String(length=255), nullable=True))

    op.create_table(
        "picks",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "source_id",
            sa.Integer(),
            sa.ForeignKey("sources.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("kind", sa.String(length=8), nullable=False),
        sa.Column("platform", sa.String(length=64), nullable=False),
        sa.Column("external_id", sa.String(length=255), nullable=False),
        sa.Column("title", sa.String(length=512), nullable=False),
        sa.Column("subtitle", sa.String(length=255), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("url", sa.String(length=2048), nullable=False),
        sa.Column("thumb_path", sa.String(length=1024), nullable=True),
        sa.Column("metadata_path", sa.String(length=1024), nullable=True),
        sa.Column("info", sa.Text(), nullable=False),
        sa.Column("area_id", sa.Integer(), nullable=True),
        sa.Column("starts_on", sa.String(length=10), nullable=True),
        sa.Column("ends_on", sa.String(length=10), nullable=True),
        sa.Column("rating", sa.Float(), nullable=True),
        sa.Column("popularity", sa.Float(), nullable=True),
        sa.Column("status", sa.String(length=8), nullable=False),
        sa.Column("imported_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.UniqueConstraint("platform", "external_id"),
        sa.CheckConstraint("kind IN ('watch', 'date')", name=op.f("ck_picks_kind")),
        sa.CheckConstraint("status IN ('ready', 'hidden', 'gone')", name=op.f("ck_picks_status")),
    )
    for column in ("source_id", "kind", "area_id", "popularity", "status"):
        op.create_index(f"ix_picks_{column}", "picks", [column])

    op.create_table(
        "pick_tags",
        sa.Column(
            "pick_id",
            sa.Integer(),
            sa.ForeignKey("picks.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column(
            "tag_id",
            sa.Integer(),
            sa.ForeignKey("tags.id", ondelete="CASCADE"),
            primary_key=True,
        ),
    )
    op.create_index("ix_pick_tags_tag_id", "pick_tags", ["tag_id"])

    op.create_table(
        "pick_verdicts",
        sa.Column(
            "user_id",
            sa.Integer(),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column(
            "pick_id",
            sa.Integer(),
            sa.ForeignKey("picks.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("value", sa.String(length=8), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.CheckConstraint("value IN ('like', 'dislike')", name=op.f("ck_pick_verdicts_value")),
    )
    op.create_index("ix_pick_verdicts_pick_id", "pick_verdicts", ["pick_id"])

    op.create_table(
        "date_areas",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("key", sa.String(length=200), nullable=False, unique=True),
        sa.Column("label", sa.String(length=200), nullable=False),
        sa.Column("last_requested_at", sa.DateTime(), nullable=True),
        sa.Column("last_job_id", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
    )
    op.create_table(
        "date_homes",
        sa.Column(
            "user_id",
            sa.Integer(),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column(
            "area_id",
            sa.Integer(),
            sa.ForeignKey("date_areas.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("set_at", sa.DateTime(), nullable=False),
    )
    op.create_table(
        "date_trips",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "user_id",
            sa.Integer(),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "area_id",
            sa.Integer(),
            sa.ForeignKey("date_areas.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("starts_on", sa.String(length=10), nullable=False),
        sa.Column("ends_on", sa.String(length=10), nullable=False),
        sa.Column("last_requested_at", sa.DateTime(), nullable=True),
        sa.Column("last_job_id", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
    )
    op.create_index("ix_date_trips_user_id", "date_trips", ["user_id"])
    op.create_table(
        "date_research",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("area_id", sa.Integer(), nullable=False),
        sa.Column("trip_id", sa.Integer(), nullable=True),
        sa.Column("user_id", sa.Integer(), nullable=True),
        sa.Column("reason", sa.String(length=16), nullable=False),
        sa.Column("job_id", sa.Integer(), nullable=True),
        sa.Column("error", sa.String(length=500), nullable=True),
        sa.Column("requested_at", sa.DateTime(), nullable=False),
    )
    for column in ("area_id", "user_id", "requested_at"):
        op.create_index(f"ix_date_research_{column}", "date_research", [column])
    op.create_table(
        "app_settings",
        sa.Column("key", sa.String(length=64), primary_key=True),
        sa.Column("value", sa.Text(), nullable=False),
    )

    # The source date ideas come from (researched with the Claude API).
    sources = sa.table(
        "sources",
        sa.column("name", sa.String),
        sa.column("platform", sa.String),
        sa.column("base_url", sa.String),
        sa.column("creator_url_suffix", sa.String),
        sa.column("tag_url_suffix", sa.String),
        sa.column("is_enabled", sa.Boolean),
        sa.column("use_proxy", sa.Boolean),
        sa.column("show_links", sa.Boolean),
        sa.column("kind", sa.String),
        sa.column("created_at", sa.DateTime),
    )
    bind = op.get_bind()
    taken = bind.execute(
        sa.text("SELECT 1 FROM sources WHERE platform = 'dateideas' OR lower(name) = 'date ideas'")
    ).first()
    if taken is None:
        op.bulk_insert(
            sources,
            [
                {
                    "name": "Date ideas",
                    "platform": "dateideas",
                    "base_url": "https://api.anthropic.com",
                    "creator_url_suffix": "",
                    "tag_url_suffix": "",
                    "is_enabled": True,
                    "use_proxy": True,
                    "show_links": True,
                    "kind": "date",
                    "created_at": datetime.now(UTC).replace(tzinfo=None),
                }
            ],
        )


def downgrade() -> None:
    op.execute("DELETE FROM sources WHERE platform = 'dateideas'")
    for table in (
        "app_settings",
        "date_research",
        "date_trips",
        "date_homes",
        "date_areas",
        "pick_verdicts",
        "pick_tags",
        "picks",
    ):
        op.drop_table(table)
    with op.batch_alter_table("sources") as batch:
        batch.drop_column("api_key")
        batch.drop_column("link_url")
