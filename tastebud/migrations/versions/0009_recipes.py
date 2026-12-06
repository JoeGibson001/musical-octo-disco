"""recipes: source kind, recipes, their tags, verdicts and collection items

Revision ID: 0009
Revises: 0008
Create Date: 2026-12-06 21:00:00.000000
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("sources") as batch:
        batch.add_column(
            sa.Column("kind", sa.String(length=8), server_default="video", nullable=False)
        )

    op.create_table(
        "recipes",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("source_id", sa.Integer(), nullable=False),
        sa.Column("creator_id", sa.Integer(), nullable=True),
        sa.Column("platform", sa.String(length=64), nullable=False),
        sa.Column("external_id", sa.String(length=255), nullable=False),
        sa.Column("title", sa.String(length=1024), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("original_url", sa.String(length=2048), nullable=False),
        sa.Column("thumb_path", sa.String(length=1024), nullable=True),
        sa.Column("metadata_path", sa.String(length=1024), nullable=True),
        sa.Column("ingredients", sa.Text(), nullable=False),
        sa.Column("prep_min", sa.Integer(), nullable=True),
        sa.Column("cook_min", sa.Integer(), nullable=True),
        sa.Column("total_min", sa.Integer(), nullable=True),
        sa.Column("servings", sa.String(length=100), nullable=True),
        sa.Column("rating_value", sa.Float(), nullable=True),
        sa.Column("rating_count", sa.Integer(), nullable=True),
        sa.Column("comment_count", sa.Integer(), nullable=True),
        sa.Column("published_at", sa.DateTime(), nullable=True),
        sa.Column("imported_at", sa.DateTime(), nullable=False),
        sa.Column("metrics_fetched_at", sa.DateTime(), nullable=True),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("popularity", sa.Float(), nullable=True),
        sa.CheckConstraint("status IN ('ready', 'hidden')", name=op.f("ck_recipes_status")),
        sa.ForeignKeyConstraint(
            ["creator_id"],
            ["creators.id"],
            name=op.f("fk_recipes_creator_id_creators"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["source_id"],
            ["sources.id"],
            name=op.f("fk_recipes_source_id_sources"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_recipes")),
        sa.UniqueConstraint("platform", "external_id", name=op.f("uq_recipes_platform")),
    )
    with op.batch_alter_table("recipes", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_recipes_creator_id"), ["creator_id"], unique=False)
        batch_op.create_index(batch_op.f("ix_recipes_popularity"), ["popularity"], unique=False)
        batch_op.create_index(batch_op.f("ix_recipes_source_id"), ["source_id"], unique=False)
        batch_op.create_index(batch_op.f("ix_recipes_status"), ["status"], unique=False)

    op.create_table(
        "recipe_tags",
        sa.Column("recipe_id", sa.Integer(), nullable=False),
        sa.Column("tag_id", sa.Integer(), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.ForeignKeyConstraint(
            ["recipe_id"],
            ["recipes.id"],
            name=op.f("fk_recipe_tags_recipe_id_recipes"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["tag_id"], ["tags.id"], name=op.f("fk_recipe_tags_tag_id_tags"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("recipe_id", "tag_id", name=op.f("pk_recipe_tags")),
    )
    with op.batch_alter_table("recipe_tags", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_recipe_tags_tag_id"), ["tag_id"], unique=False)

    op.create_table(
        "recipe_verdicts",
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("recipe_id", sa.Integer(), nullable=False),
        sa.Column("value", sa.String(length=8), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.CheckConstraint("value IN ('like', 'dislike')", name=op.f("ck_recipe_verdicts_value")),
        sa.ForeignKeyConstraint(
            ["recipe_id"],
            ["recipes.id"],
            name=op.f("fk_recipe_verdicts_recipe_id_recipes"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_recipe_verdicts_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("user_id", "recipe_id", name=op.f("pk_recipe_verdicts")),
    )
    with op.batch_alter_table("recipe_verdicts", schema=None) as batch_op:
        batch_op.create_index(
            batch_op.f("ix_recipe_verdicts_recipe_id"), ["recipe_id"], unique=False
        )

    op.create_table(
        "recipe_collection_items",
        sa.Column("collection_id", sa.Integer(), nullable=False),
        sa.Column("recipe_id", sa.Integer(), nullable=False),
        sa.Column("added_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(
            ["collection_id"],
            ["collections.id"],
            name=op.f("fk_recipe_collection_items_collection_id_collections"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["recipe_id"],
            ["recipes.id"],
            name=op.f("fk_recipe_collection_items_recipe_id_recipes"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint(
            "collection_id", "recipe_id", name=op.f("pk_recipe_collection_items")
        ),
    )
    with op.batch_alter_table("recipe_collection_items", schema=None) as batch_op:
        batch_op.create_index(
            batch_op.f("ix_recipe_collection_items_added_at"), ["added_at"], unique=False
        )
        batch_op.create_index(
            batch_op.f("ix_recipe_collection_items_recipe_id"), ["recipe_id"], unique=False
        )


def downgrade() -> None:
    op.drop_table("recipe_collection_items")
    op.drop_table("recipe_verdicts")
    op.drop_table("recipe_tags")
    op.drop_table("recipes")
    with op.batch_alter_table("sources") as batch:
        batch.drop_column("kind")
