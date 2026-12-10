"""Experimental features (CLAUDE.md section 19): one row of settings per user, plus the
state of their timed mode. No row means every feature is off with default settings."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import Boolean, Float, ForeignKey, Integer, String, false
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base, UTCDateTime, utcnow


class ExperimentSettings(Base):
    """timed_*: the feed only works while a timer the user set is running, and not at
    all during the cooldown after it. shrink_*: videos slowly shrink as you watch
    (the front end keeps the progress; only the settings live here)."""

    __tablename__ = "experiment_settings"

    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    timed_enabled: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    timer_max_minutes: Mapped[int] = mapped_column(Integer, default=30, server_default="30")
    cooldown_minutes: Mapped[int] = mapped_column(Integer, default=60, server_default="60")
    timer_ends_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    cooldown_ends_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    shrink_enabled: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    # Percent of the screen lost per minute of watching.
    shrink_rate: Mapped[float] = mapped_column(Float, default=1.0, server_default="1.0")
    # How long it takes to grow back to full size (after 5 minutes without videos).
    shrink_restore_minutes: Mapped[int] = mapped_column(Integer, default=10, server_default="10")
    # Fading colour: the feed loses colour as you browse (percent a minute), like shrinking.
    fade_enabled: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    fade_rate: Mapped[float] = mapped_column(Float, default=2.0, server_default="2.0")
    fade_restore_minutes: Mapped[int] = mapped_column(Integer, default=10, server_default="10")
    # Cook one: after every cook_every likes, pick one to cook (added to "To cook").
    cook_enabled: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    cook_every: Mapped[int] = mapped_column(Integer, default=5, server_default="5")
    # Daily allowance: this many new videos and recipes a day in the main feeds.
    allowance_enabled: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    allowance_daily: Mapped[int] = mapped_column(Integer, default=40, server_default="40")
    # Growing friction: after friction_after items, each next one waits friction_step
    # seconds longer (the front end does it).
    friction_enabled: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    friction_after: Mapped[int] = mapped_column(Integer, default=20, server_default="20")
    friction_step: Mapped[float] = mapped_column(Float, default=0.5, server_default="0.5")
    # Obsession mode: after every obsession_every likes, pick a creator; until obsession_until
    # the feed is only them. The app keeps fetching more of them, each fetch
    # looking twice as deep (obsession_depth) as the last.
    obsession_enabled: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    obsession_every: Mapped[int] = mapped_column(Integer, default=5, server_default="5")
    obsession_creator_id: Mapped[int | None] = mapped_column(Integer)
    obsession_until: Mapped[datetime | None] = mapped_column(UTCDateTime)
    obsession_depth: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    obsession_fetched_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    obsession_job_id: Mapped[int | None] = mapped_column(Integer)
    # How long an obsession lasts, in hours; 0 means until midnight.
    obsession_hours: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    # Go deeper: the mood's videos are held back at first, then let in more and more over
    # deeper_minutes of browsing (a session starts again after 5 minutes away).
    deeper_enabled: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    deeper_minutes: Mapped[int] = mapped_column(Integer, default=30, server_default="30")
    deeper_mood_id: Mapped[int | None] = mapped_column(Integer)
    deeper_started_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    deeper_seen_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    # Fast scroll: each video plays fast_seconds from its middle, then the next one comes
    # on by itself (the front end does it).
    fast_enabled: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    fast_seconds: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    # Glide: instead of jumping, the feed keeps moving and every video on screen plays.
    fast_glide: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, onupdate=utcnow)


class ObsessionCount(Base):
    """Obsession mode history: how many times a user picked each creator, and when last.
    The picker offers them again, and the Taste screen lists them."""

    __tablename__ = "obsession_counts"

    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    creator_id: Mapped[int] = mapped_column(
        ForeignKey("creators.id", ondelete="CASCADE"), primary_key=True, index=True
    )
    times: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    last_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


class ObsessionStart(Base):
    """Each time a user started an obsession, and with whom (the Stats screen counts them
    per week, month and year; obsession_counts holds the totals, from before too)."""

    __tablename__ = "obsession_starts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    creator_id: Mapped[int] = mapped_column(
        ForeignKey("creators.id", ondelete="CASCADE"), index=True
    )
    started_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, index=True)


class RestMessage(Base):
    """A heading and message for timed mode's "Time's up" screen. The app picks one at
    random each time the screen opens; super admins edit the list on the admin page."""

    __tablename__ = "rest_messages"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    title: Mapped[str] = mapped_column(String(60))
    body: Mapped[str] = mapped_column(String(200))
    sort_order: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
