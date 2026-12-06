"""Text recipes from recipe websites (CLAUDE.md section 17).

Recipes share sources, creators (the author) and tags with videos, so taste
carries across both feeds. Their verdicts and collection items have their own
tables because they point at recipes, not videos.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    CheckConstraint,
    Column,
    Float,
    ForeignKey,
    Integer,
    String,
    Table,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base, UTCDateTime, utcnow
from app.models.media import Creator, Source, Tag

RECIPE_READY = "ready"
RECIPE_HIDDEN = "hidden"
RECIPE_STATUSES = (RECIPE_READY, RECIPE_HIDDEN)

# Why a tag is on a recipe. Course and cuisine also take a light dislike.
TAG_INGREDIENT = "ingredient"
TAG_COURSE = "course"
TAG_CUISINE = "cuisine"
TAG_CATEGORY = "category"
RECIPE_TAG_KINDS = (TAG_COURSE, TAG_CUISINE, TAG_INGREDIENT, TAG_CATEGORY)

recipe_tags = Table(
    "recipe_tags",
    Base.metadata,
    Column("recipe_id", ForeignKey("recipes.id", ondelete="CASCADE"), primary_key=True),
    Column("tag_id", ForeignKey("tags.id", ondelete="CASCADE"), primary_key=True, index=True),
    Column("kind", String(16), nullable=False, default=TAG_INGREDIENT),
)


class Recipe(Base):
    """One recipe page. The method stays on the site; the app shows the rest."""

    __tablename__ = "recipes"
    __table_args__ = (
        UniqueConstraint("platform", "external_id"),
        CheckConstraint("status IN ('ready', 'hidden')", name="status"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    source_id: Mapped[int] = mapped_column(ForeignKey("sources.id", ondelete="CASCADE"), index=True)
    creator_id: Mapped[int | None] = mapped_column(
        ForeignKey("creators.id", ondelete="SET NULL"), index=True
    )
    platform: Mapped[str] = mapped_column(String(64))
    external_id: Mapped[str] = mapped_column(String(255))
    title: Mapped[str] = mapped_column(String(1024), default="")
    description: Mapped[str] = mapped_column(Text, default="")
    original_url: Mapped[str] = mapped_column(String(2048))
    thumb_path: Mapped[str | None] = mapped_column(String(1024))
    metadata_path: Mapped[str | None] = mapped_column(String(1024))
    # The ingredient lines as the site writes them, JSON list.
    ingredients: Mapped[str] = mapped_column(Text, default="[]")
    prep_min: Mapped[int | None] = mapped_column(Integer)
    cook_min: Mapped[int | None] = mapped_column(Integer)
    total_min: Mapped[int | None] = mapped_column(Integer)
    servings: Mapped[str | None] = mapped_column(String(100))
    rating_value: Mapped[float | None] = mapped_column(Float)
    rating_count: Mapped[int | None] = mapped_column(Integer)
    comment_count: Mapped[int | None] = mapped_column(Integer)
    published_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    imported_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    metrics_fetched_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    status: Mapped[str] = mapped_column(String(16), default=RECIPE_READY, index=True)
    popularity: Mapped[float | None] = mapped_column(Float, index=True)

    source: Mapped[Source] = relationship()
    creator: Mapped[Creator | None] = relationship()
    tags: Mapped[list[Tag]] = relationship(secondary=recipe_tags, lazy="selectin", viewonly=True)


class RecipeVerdict(Base):
    """A user's like or dislike of a recipe. A recipe is 'seen' once it has one."""

    __tablename__ = "recipe_verdicts"
    __table_args__ = (CheckConstraint("value IN ('like', 'dislike')", name="value"),)

    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    recipe_id: Mapped[int] = mapped_column(
        ForeignKey("recipes.id", ondelete="CASCADE"), primary_key=True, index=True
    )
    value: Mapped[str] = mapped_column(String(8))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, onupdate=utcnow)


class RecipeCollectionItem(Base):
    """A recipe in a collection (Liked, Favourites and custom ones hold both kinds)."""

    __tablename__ = "recipe_collection_items"

    collection_id: Mapped[int] = mapped_column(
        ForeignKey("collections.id", ondelete="CASCADE"), primary_key=True
    )
    recipe_id: Mapped[int] = mapped_column(
        ForeignKey("recipes.id", ondelete="CASCADE"), primary_key=True, index=True
    )
    added_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, index=True)
