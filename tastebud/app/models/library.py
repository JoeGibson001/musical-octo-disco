"""Per-user data: verdicts, views, taste scores, collections, moods and hidden items."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    UniqueConstraint,
    false,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base, UTCDateTime, utcnow

LIKE = "like"
DISLIKE = "dislike"
VERDICT_VALUES = (LIKE, DISLIKE)

ENTITY_CREATOR = "creator"
ENTITY_TAG = "tag"

COLLECTION_LIKED = "liked"
COLLECTION_FAVOURITES = "favourites"
COLLECTION_CUSTOM = "custom"
COLLECTION_KINDS = (COLLECTION_LIKED, COLLECTION_FAVOURITES, COLLECTION_CUSTOM)


class Verdict(Base):
    """A user's like or dislike of a video. One per user and video."""

    __tablename__ = "verdicts"
    __table_args__ = (CheckConstraint("value IN ('like', 'dislike')", name="value"),)

    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    video_id: Mapped[int] = mapped_column(
        ForeignKey("videos.id", ondelete="CASCADE"), primary_key=True, index=True
    )
    value: Mapped[str] = mapped_column(String(8))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, onupdate=utcnow)


class View(Base):
    """How much of a video a user has watched."""

    __tablename__ = "views"

    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    video_id: Mapped[int] = mapped_column(
        ForeignKey("videos.id", ondelete="CASCADE"), primary_key=True, index=True
    )
    watched_s: Mapped[float] = mapped_column(Float, default=0.0)
    completed: Mapped[bool] = mapped_column(default=False)
    # It was on screen and the user scrolled on past it: it counts as seen.
    passed: Mapped[bool] = mapped_column(default=False, server_default=false())
    last_viewed_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    # When it was first watched (null for views from before v0.1.27): the daily allowance.
    first_viewed_at: Mapped[datetime | None] = mapped_column(UTCDateTime, default=utcnow)


class Score(Base):
    """A user's running taste score for one creator or tag (services/scoring)."""

    __tablename__ = "scores"
    __table_args__ = (
        CheckConstraint("entity_type IN ('creator', 'tag')", name="entity_type"),
        Index("ix_scores_user_type", "user_id", "entity_type"),
    )

    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    entity_type: Mapped[str] = mapped_column(String(8), primary_key=True)
    entity_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    likes: Mapped[int] = mapped_column(Integer, default=0)
    dislikes: Mapped[int] = mapped_column(Integer, default=0)
    score: Mapped[float] = mapped_column(Float, default=0.0)


class Collection(Base):
    __tablename__ = "collections"
    __table_args__ = (
        CheckConstraint("kind IN ('liked', 'favourites', 'custom')", name="kind"),
        UniqueConstraint("user_id", "name"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(100))
    kind: Mapped[str] = mapped_column(String(16), default=COLLECTION_CUSTOM)
    sort_order: Mapped[int] = mapped_column(Integer, default=0)
    # How its feed is shown: a sort (None = the default, recently added) and whether
    # it shows only videos you haven't watched and recipes you haven't judged.
    feed_sort: Mapped[str | None] = mapped_column(String(16), nullable=True)
    new_only: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)

    items: Mapped[list[CollectionItem]] = relationship(
        cascade="all, delete-orphan", passive_deletes=True
    )


class CollectionItem(Base):
    __tablename__ = "collection_items"

    collection_id: Mapped[int] = mapped_column(
        ForeignKey("collections.id", ondelete="CASCADE"), primary_key=True
    )
    video_id: Mapped[int] = mapped_column(
        ForeignKey("videos.id", ondelete="CASCADE"), primary_key=True, index=True
    )
    added_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, index=True)


MOOD_CUSTOM = "custom"
MOOD_FOLLOWING = "following"  # built in: the creators you follow, kept in step by follows
MOOD_KINDS = (MOOD_CUSTOM, MOOD_FOLLOWING)
MOOD_INCLUDE = "include"  # videos and recipes from its creators or with its tags
MOOD_EXCLUDE = "exclude"  # everything except those
MOOD_MODES = (MOOD_INCLUDE, MOOD_EXCLUDE)


class Mood(Base):
    """A smart group: videos whose creator or any tag matches one of its rules."""

    __tablename__ = "moods"
    __table_args__ = (UniqueConstraint("user_id", "name"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(60))
    icon: Mapped[str] = mapped_column(String(16), default="")
    kind: Mapped[str] = mapped_column(String(16), default=MOOD_CUSTOM, server_default=MOOD_CUSTOM)
    mode: Mapped[str] = mapped_column(String(8), default=MOOD_INCLUDE, server_default=MOOD_INCLUDE)
    sort_order: Mapped[int] = mapped_column(Integer, default=0)
    # Feed sort (None = the default, most popular) and only-new switch.
    feed_sort: Mapped[str | None] = mapped_column(String(16), nullable=True)
    new_only: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)

    rules: Mapped[list[MoodRule]] = relationship(
        cascade="all, delete-orphan", passive_deletes=True, lazy="selectin"
    )


class MoodRule(Base):
    """One creator or tag that puts a video in a mood."""

    __tablename__ = "mood_rules"
    __table_args__ = (CheckConstraint("entity_type IN ('creator', 'tag')", name="entity_type"),)

    mood_id: Mapped[int] = mapped_column(
        ForeignKey("moods.id", ondelete="CASCADE"), primary_key=True
    )
    entity_type: Mapped[str] = mapped_column(String(8), primary_key=True)
    entity_id: Mapped[int] = mapped_column(Integer, primary_key=True)


class Follow(Base):
    """A user follows a creator (requesters and up): an importer watch keeps fetching
    their new videos, they're in the user's Following mood, and the feed leans to them."""

    __tablename__ = "follows"

    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    creator_id: Mapped[int] = mapped_column(
        ForeignKey("creators.id", ondelete="CASCADE"), primary_key=True, index=True
    )
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


class HiddenEntity(Base):
    """A creator or tag a user has hidden for themselves (Taste screen)."""

    __tablename__ = "user_hidden"
    __table_args__ = (CheckConstraint("entity_type IN ('creator', 'tag')", name="entity_type"),)

    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    entity_type: Mapped[str] = mapped_column(String(8), primary_key=True)
    entity_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
