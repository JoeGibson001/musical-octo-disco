"""Importer database models. Import from here so every table is registered."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
    false,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base, UTCDateTime, utcnow

JOB_QUEUED = "queued"
JOB_RUNNING = "running"
JOB_DONE = "done"
JOB_FAILED = "failed"

JOB_KIND_IMPORT = "import"
JOB_KIND_WATCH = "watch"

# Why a job ran (shown in tastebud's video info): a scheduled or manual watch check, a
# followed creator's watch, "Fetch more", a link imported from the request panel, or
# obsession mode asking for more of a creator.
ORIGIN_WATCH = "watch"
ORIGIN_FOLLOW = "follow"
ORIGIN_FETCH = "fetch"
ORIGIN_IMPORT = "import"
ORIGIN_OBSESSION = "obsession"
# A Jellyfin sync started by hand, and a date idea research run (CLAUDE.md section 22).
ORIGIN_SYNC = "sync"
ORIGIN_RESEARCH = "research"
ORIGINS = (
    ORIGIN_WATCH,
    ORIGIN_FOLLOW,
    ORIGIN_FETCH,
    ORIGIN_IMPORT,
    ORIGIN_OBSESSION,
    ORIGIN_SYNC,
    ORIGIN_RESEARCH,
)

# What a job, watch or download is about. Recipes come from recipe websites
# (services/recipes.py), not yt-dlp.
MEDIA_VIDEO = "video"
MEDIA_RECIPE = "recipe"
# Movies and series from a Jellyfin server, and date ideas researched with Claude.
MEDIA_JELLYFIN = "jellyfin"
MEDIA_DATE = "date"
WATCH_MEDIA = (MEDIA_VIDEO, MEDIA_RECIPE, MEDIA_JELLYFIN)

WATCH_KINDS = ("creator", "tag", "url")

SLOT_PENDING = "pending"
SLOT_QUEUED = "queued"
SLOT_DONE = "done"
SLOT_FAILED = "failed"
SLOT_SKIPPED = "skipped"

DOWNLOAD_OK = "ok"
DOWNLOAD_DELETED = "deleted"
# A page that turned out not to be a recipe: remembered so it is never fetched again.
DOWNLOAD_NOT_RECIPE = "not_recipe"
# A video that could not be downloaded (private, removed, region blocked...). It is
# tried again at most DOWNLOAD_MAX_FAILURES times in all, no sooner than
# DOWNLOAD_RETRY_DAYS after the last try.
DOWNLOAD_FAILED = "failed"
DOWNLOAD_MAX_FAILURES = 3
DOWNLOAD_RETRY_DAYS = 7
# A job the importer stopped in the middle of this many times is failed, not retried.
JOB_MAX_ATTEMPTS = 2


class Job(Base):
    """One import run: a one-off URL (kind "import") or a watch check (kind "watch")."""

    __tablename__ = "jobs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    kind: Mapped[str] = mapped_column(String(16), default="import")
    url: Mapped[str] = mapped_column(String(2048))
    media: Mapped[str] = mapped_column(String(16), default=MEDIA_VIDEO, server_default=MEDIA_VIDEO)
    # The tastebud source's platform key, when tastebud knows it (recipe imports).
    platform: Mapped[str | None] = mapped_column(String(64))
    max_items: Mapped[int | None] = mapped_column(Integer)
    watch_id: Mapped[int | None] = mapped_column(Integer, index=True)
    # ORIGINS; None for jobs from before it was recorded.
    origin: Mapped[str | None] = mapped_column(String(16))
    # The tastebud username that asked for it (fetch, import, follow), if any.
    requested_by: Mapped[str | None] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(16), default=JOB_QUEUED, index=True)
    # How many times it has started running (a crash mid-job leaves it "running").
    attempts: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    started_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    finished_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    found: Mapped[int] = mapped_column(Integer, default=0)
    new: Mapped[int] = mapped_column(Integer, default=0)
    skipped: Mapped[int] = mapped_column(Integer, default=0)
    failed: Mapped[int] = mapped_column(Integer, default=0)
    metrics_updated: Mapped[int] = mapped_column(Integer, default=0)
    error: Mapped[str | None] = mapped_column(Text)
    log: Mapped[str] = mapped_column(Text, default="")
    # JSON: what a date idea research run is for (place, dates, count, ideas to avoid).
    params: Mapped[str | None] = mapped_column(Text)
    # What a research run cost in US$ (Claude tokens and web searches), for the monthly cap.
    cost_usd: Mapped[float | None] = mapped_column(Float)


class Download(Base):
    """Every video ever downloaded. A row (even 'deleted') stops it being fetched again."""

    __tablename__ = "downloads"
    __table_args__ = (UniqueConstraint("platform", "external_id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    platform: Mapped[str] = mapped_column(String(64))
    external_id: Mapped[str] = mapped_column(String(255))
    job_id: Mapped[int | None] = mapped_column(Integer)
    media: Mapped[str] = mapped_column(String(16), default=MEDIA_VIDEO, server_default=MEDIA_VIDEO)
    title: Mapped[str] = mapped_column(String(1024), default="")
    file_path: Mapped[str] = mapped_column(String(1024))
    metadata_path: Mapped[str] = mapped_column(String(1024))
    status: Mapped[str] = mapped_column(String(16), default=DOWNLOAD_OK)
    registered: Mapped[bool] = mapped_column(Boolean, default=False)
    # True once tastebud knows which job found it (sent with the registration, or later
    # for downloads from before that).
    origin_sent: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    # Reposts: three frames' hashes (transcode.fingerprint); "" when none could be made.
    # fingerprint_sent: tastebud has it.
    fingerprint: Mapped[str | None] = mapped_column(String(64))
    fingerprint_sent: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    # When the source published it; metrics stop being refreshed once it's old.
    published_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    # DOWNLOAD_FAILED rows: how many tries failed, and when the last one did.
    failures: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    failed_at: Mapped[datetime | None] = mapped_column(UTCDateTime)


class Watch(Base):
    """A creator, tag or URL the importer checks for new videos (CLAUDE.md section 11)."""

    __tablename__ = "watches"
    __table_args__ = (CheckConstraint("kind IN ('creator', 'tag', 'url')", name="kind"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    kind: Mapped[str] = mapped_column(String(16))
    url: Mapped[str] = mapped_column(String(2048), unique=True)
    media: Mapped[str] = mapped_column(String(16), default=MEDIA_VIDEO, server_default=MEDIA_VIDEO)
    # The creator handle or tag (creator and tag watches).
    name: Mapped[str | None] = mapped_column(String(255))
    # The tastebud source (platform key and id), when known. Rate-limit cooldowns
    # are per source: platform, or the URL's host for a URL watch without one.
    platform: Mapped[str | None] = mapped_column(String(64))
    source_id: Mapped[int | None] = mapped_column(Integer)
    label: Mapped[str] = mapped_column(String(255), default="")
    # "follow": made because someone followed the creator in tastebud; else "watch".
    origin: Mapped[str] = mapped_column(String(16), default="watch", server_default="watch")
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    # False until the first successful check (which takes INITIAL_IMPORT_LIMIT videos).
    initial_done: Mapped[bool] = mapped_column(Boolean, default=False)
    last_checked_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    last_status: Mapped[str | None] = mapped_column(String(16))
    last_error: Mapped[str | None] = mapped_column(Text)
    last_found: Mapped[int] = mapped_column(Integer, default=0)
    last_new: Mapped[int] = mapped_column(Integer, default=0)
    last_job_id: Mapped[int | None] = mapped_column(Integer)
    total_new: Mapped[int] = mapped_column(Integer, default=0)


class ScheduleSlot(Base):
    """One planned check in a day's schedule (the day is an Australia/Sydney date)."""

    __tablename__ = "schedule"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    day: Mapped[str] = mapped_column(String(10), index=True)
    watch_id: Mapped[int] = mapped_column(ForeignKey("watches.id", ondelete="CASCADE"), index=True)
    run_at: Mapped[datetime] = mapped_column(UTCDateTime, index=True)
    status: Mapped[str] = mapped_column(String(16), default=SLOT_PENDING)
    job_id: Mapped[int | None] = mapped_column(Integer)
    note: Mapped[str | None] = mapped_column(String(255))


class Cooldown(Base):
    """A source that rate limited us: its watches are skipped until `until`."""

    __tablename__ = "cooldowns"

    source_key: Mapped[str] = mapped_column(String(255), primary_key=True)
    strikes: Mapped[int] = mapped_column(Integer, default=0)
    until: Mapped[datetime | None] = mapped_column(UTCDateTime)
    reason: Mapped[str | None] = mapped_column(Text)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


__all__ = [
    "DOWNLOAD_DELETED",
    "DOWNLOAD_FAILED",
    "DOWNLOAD_MAX_FAILURES",
    "DOWNLOAD_NOT_RECIPE",
    "DOWNLOAD_OK",
    "DOWNLOAD_RETRY_DAYS",
    "JOB_DONE",
    "JOB_FAILED",
    "JOB_KIND_IMPORT",
    "JOB_KIND_WATCH",
    "JOB_MAX_ATTEMPTS",
    "JOB_QUEUED",
    "JOB_RUNNING",
    "MEDIA_DATE",
    "MEDIA_JELLYFIN",
    "MEDIA_RECIPE",
    "MEDIA_VIDEO",
    "ORIGINS",
    "ORIGIN_FETCH",
    "ORIGIN_FOLLOW",
    "ORIGIN_IMPORT",
    "ORIGIN_OBSESSION",
    "ORIGIN_RESEARCH",
    "ORIGIN_SYNC",
    "ORIGIN_WATCH",
    "SLOT_DONE",
    "SLOT_FAILED",
    "SLOT_PENDING",
    "SLOT_QUEUED",
    "SLOT_SKIPPED",
    "WATCH_KINDS",
    "WATCH_MEDIA",
    "Cooldown",
    "Download",
    "Job",
    "ScheduleSlot",
    "Watch",
]
