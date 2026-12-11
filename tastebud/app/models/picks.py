"""Picks: Movies and TV, and Date ideas (CLAUDE.md section 22).

One table holds both categories (kind "watch" or "date"). They share sources and tags
with videos and recipes; verdicts have their own table. Linked accounts (section 18)
see what they both like.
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
from app.models.media import Source, Tag

PICK_WATCH = "watch"
PICK_DATE = "date"
PICK_KINDS = (PICK_WATCH, PICK_DATE)

PICK_READY = "ready"
PICK_HIDDEN = "hidden"  # an admin hid it
PICK_GONE = "gone"  # no longer on the server (Jellyfin) or out of date (an event that's over)
PICK_STATUSES = (PICK_READY, PICK_HIDDEN, PICK_GONE)

pick_tags = Table(
    "pick_tags",
    Base.metadata,
    Column("pick_id", ForeignKey("picks.id", ondelete="CASCADE"), primary_key=True),
    Column("tag_id", ForeignKey("tags.id", ondelete="CASCADE"), primary_key=True, index=True),
)


class Pick(Base):
    """A movie or series (from a Jellyfin server) or a date idea (researched)."""

    __tablename__ = "picks"
    __table_args__ = (
        UniqueConstraint("platform", "external_id"),
        CheckConstraint("kind IN ('watch', 'date')", name="kind"),
        CheckConstraint("status IN ('ready', 'hidden', 'gone')", name="status"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    source_id: Mapped[int] = mapped_column(ForeignKey("sources.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(8), index=True)
    platform: Mapped[str] = mapped_column(String(64))
    external_id: Mapped[str] = mapped_column(String(255))
    title: Mapped[str] = mapped_column(String(512), default="")
    # A short line under the title, e.g. "2019 · Movie · 2h 10m" or "Free · Evening".
    subtitle: Mapped[str] = mapped_column(String(255), default="")
    description: Mapped[str] = mapped_column(Text, default="")
    # Where "Open" goes (the Jellyfin page, the venue's website). May be empty.
    url: Mapped[str] = mapped_column(String(2048), default="")
    thumb_path: Mapped[str | None] = mapped_column(String(1024))
    metadata_path: Mapped[str | None] = mapped_column(String(1024))
    # Everything else, JSON: year, type, runtime, rating, genres / price, when, where...
    info: Mapped[str] = mapped_column(Text, default="{}")
    # For date ideas: the area it was researched for (date_areas.id) and, for an event,
    # the days it's on (ISO dates).
    area_id: Mapped[int | None] = mapped_column(Integer, index=True)
    starts_on: Mapped[str | None] = mapped_column(String(10))
    ends_on: Mapped[str | None] = mapped_column(String(10))
    rating: Mapped[float | None] = mapped_column(Float)
    popularity: Mapped[float | None] = mapped_column(Float, index=True)
    status: Mapped[str] = mapped_column(String(8), default=PICK_READY, index=True)
    imported_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, onupdate=utcnow)

    source: Mapped[Source] = relationship()
    tags: Mapped[list[Tag]] = relationship(secondary=pick_tags, lazy="selectin")


class PickVerdict(Base):
    """A user's like or dislike of a pick. A pick is 'seen' once it has one."""

    __tablename__ = "pick_verdicts"
    __table_args__ = (CheckConstraint("value IN ('like', 'dislike')", name="value"),)

    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    pick_id: Mapped[int] = mapped_column(
        ForeignKey("picks.id", ondelete="CASCADE"), primary_key=True, index=True
    )
    value: Mapped[str] = mapped_column(String(8))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, onupdate=utcnow)


class DateArea(Base):
    """A place date ideas are researched for: someone's home area or a trip's place.
    `key` is the place as typed, lowercased with spaces tidied, so the same place shares
    one pool of ideas."""

    __tablename__ = "date_areas"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    key: Mapped[str] = mapped_column(String(200), unique=True)
    label: Mapped[str] = mapped_column(String(200))
    # When research was last asked for (weekly runs count from here) and its job.
    last_requested_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    last_job_id: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


class DateHome(Base):
    """A user's home area for date ideas."""

    __tablename__ = "date_homes"

    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    area_id: Mapped[int] = mapped_column(ForeignKey("date_areas.id", ondelete="CASCADE"))
    set_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)

    area: Mapped[DateArea] = relationship(lazy="joined")


class DateTrip(Base):
    """Travel mode: where a user will be on certain days. It gets its own date ideas,
    shared with their linked accounts."""

    __tablename__ = "date_trips"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    area_id: Mapped[int] = mapped_column(ForeignKey("date_areas.id", ondelete="CASCADE"))
    starts_on: Mapped[str] = mapped_column(String(10))  # ISO date
    ends_on: Mapped[str] = mapped_column(String(10))
    last_requested_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    last_job_id: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)

    area: Mapped[DateArea] = relationship(lazy="joined")


class DateResearch(Base):
    """Every research run asked for, for the daily limits and the admin page."""

    __tablename__ = "date_research"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    area_id: Mapped[int] = mapped_column(Integer, index=True)
    trip_id: Mapped[int | None] = mapped_column(Integer)
    # Who caused it (ran out of ideas, added a trip); None for the weekly refresh.
    user_id: Mapped[int | None] = mapped_column(Integer, index=True)
    reason: Mapped[str] = mapped_column(String(16))  # weekly, more, trip, admin, area
    job_id: Mapped[int | None] = mapped_column(Integer)
    error: Mapped[str | None] = mapped_column(String(500))
    requested_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, index=True)


class AppSetting(Base):
    """Admin settings stored as text (e.g. the date idea research settings)."""

    __tablename__ = "app_settings"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[str] = mapped_column(Text, default="")
