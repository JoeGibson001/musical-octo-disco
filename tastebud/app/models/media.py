"""Sources (websites), creators, videos, their metrics history and tags."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Column,
    Float,
    ForeignKey,
    Integer,
    String,
    Table,
    Text,
    UniqueConstraint,
    true,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base, UTCDateTime, utcnow

VIDEO_READY = "ready"
VIDEO_MISSING = "missing"
VIDEO_HIDDEN = "hidden"
VIDEO_STATUSES = (VIDEO_READY, VIDEO_MISSING, VIDEO_HIDDEN)


video_tags = Table(
    "video_tags",
    Base.metadata,
    Column("video_id", ForeignKey("videos.id", ondelete="CASCADE"), primary_key=True),
    Column("tag_id", ForeignKey("tags.id", ondelete="CASCADE"), primary_key=True, index=True),
)


class Source(Base):
    """A website videos come from, e.g. YouTube. `platform` is the yt-dlp extractor key."""

    __tablename__ = "sources"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(64), unique=True)
    platform: Mapped[str] = mapped_column(String(64), unique=True)
    base_url: Mapped[str] = mapped_column(String(255))
    # Appended to base_url to build watch URLs; {name} is the handle or tag.
    creator_url_suffix: Mapped[str] = mapped_column(String(255), default="")
    tag_url_suffix: Mapped[str] = mapped_column(String(255), default="")
    is_enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    # When the importer has a proxy (PROXY_URL), fetch from this site through it.
    # Off: this site connects directly (DNS still goes over HTTPS).
    use_proxy: Mapped[bool] = mapped_column(Boolean, default=True, server_default=true())
    # Off: the app never links back to this site (no "Open on", no links to it in
    # descriptions), and the API leaves out its video and creator URLs.
    show_links: Mapped[bool] = mapped_column(Boolean, default=True, server_default=true())
    # "video" (the default), "recipe" (a recipe website, imported as recipes), "watch"
    # (movies and TV from a Jellyfin server) or "date" (researched date ideas).
    kind: Mapped[str] = mapped_column(String(8), default="video", server_default="video")
    # Jellyfin: where phones open items (defaults to base_url), and the server's API key.
    # The key is never sent to the browser; the importer reads it over /internal.
    link_url: Mapped[str | None] = mapped_column(String(255))
    api_key: Mapped[str | None] = mapped_column(String(255))

    @property
    def has_api_key(self) -> bool:
        return bool(self.api_key)

    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


class Creator(Base):
    __tablename__ = "creators"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    source_id: Mapped[int] = mapped_column(ForeignKey("sources.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(255))
    handle: Mapped[str | None] = mapped_column(String(255), index=True)
    external_id: Mapped[str | None] = mapped_column(String(255), index=True)
    url: Mapped[str | None] = mapped_column(String(1024))
    avatar_path: Mapped[str | None] = mapped_column(String(1024))
    follower_count: Mapped[int | None] = mapped_column(BigInteger)
    is_hidden: Mapped[bool] = mapped_column(Boolean, default=False)

    source: Mapped[Source] = relationship()


class Tag(Base):
    __tablename__ = "tags"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(100), unique=True)
    is_hidden: Mapped[bool] = mapped_column(Boolean, default=False)
    # Names merged into this tag: imports with one of them get this tag instead.
    aliases: Mapped[list[TagAlias]] = relationship(
        back_populates="tag",
        lazy="selectin",
        cascade="all, delete-orphan",
        order_by="TagAlias.name",
    )


class TagAlias(Base):
    """A merge rule: a tag name that was merged into (or renamed to) another tag. Videos
    and recipes imported with this name get the tag it points to."""

    __tablename__ = "tag_aliases"

    name: Mapped[str] = mapped_column(String(100), primary_key=True)
    tag_id: Mapped[int] = mapped_column(ForeignKey("tags.id", ondelete="CASCADE"), index=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)

    tag: Mapped[Tag] = relationship(back_populates="aliases")


class Video(Base):
    """One downloaded video. Paths are relative to the media root.

    The latest metrics are copied onto the video (view_count etc.) so the feed can
    rank without joining the history; `popularity` is computed by services/ranking.
    """

    __tablename__ = "videos"
    __table_args__ = (
        UniqueConstraint("platform", "external_id"),
        CheckConstraint("status IN ('ready', 'missing', 'hidden')", name="status"),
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
    file_path: Mapped[str] = mapped_column(String(1024))
    thumb_path: Mapped[str | None] = mapped_column(String(1024))
    metadata_path: Mapped[str | None] = mapped_column(String(1024))
    duration_s: Mapped[float | None] = mapped_column(Float)
    width: Mapped[int | None] = mapped_column(Integer)
    height: Mapped[int | None] = mapped_column(Integer)
    published_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    imported_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    status: Mapped[str] = mapped_column(String(16), default=VIDEO_READY, index=True)
    view_count: Mapped[int | None] = mapped_column(BigInteger)
    like_count: Mapped[int | None] = mapped_column(BigInteger)
    comment_count: Mapped[int | None] = mapped_column(BigInteger)
    repost_count: Mapped[int | None] = mapped_column(BigInteger)
    metrics_fetched_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    popularity: Mapped[float | None] = mapped_column(Float, index=True)
    # Which importer job found it, and why that job ran (watch, follow, fetch, import or
    # obsession), with the watch label or URL and who asked. Set once, never changed.
    found_job_id: Mapped[int | None] = mapped_column(Integer)
    found_kind: Mapped[str | None] = mapped_column(String(16))
    found_label: Mapped[str | None] = mapped_column(String(1024))
    found_by_user: Mapped[str | None] = mapped_column(String(64))
    # Reposts (services/reposts.py): the importer's fingerprint of three frames, and the
    # group of videos that are the same clip (the lowest id in it; None when there's none).
    fingerprint: Mapped[str | None] = mapped_column(String(64))
    repost_group: Mapped[int | None] = mapped_column(Integer, index=True)

    source: Mapped[Source] = relationship()
    creator: Mapped[Creator | None] = relationship()
    tags: Mapped[list[Tag]] = relationship(secondary=video_tags, lazy="selectin")


class VideoMetrics(Base):
    """One metrics reading from the source site. Kept as history for trends."""

    __tablename__ = "video_metrics"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    video_id: Mapped[int] = mapped_column(ForeignKey("videos.id", ondelete="CASCADE"), index=True)
    view_count: Mapped[int | None] = mapped_column(BigInteger)
    like_count: Mapped[int | None] = mapped_column(BigInteger)
    comment_count: Mapped[int | None] = mapped_column(BigInteger)
    repost_count: Mapped[int | None] = mapped_column(BigInteger)
    fetched_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, index=True)


class CreatorFetch(Base):
    """When opening a creator's videos last asked the importer for more of them, and how
    deep (services/creator_fetch.py). No foreign key: a row for a merged or deleted
    creator is harmless."""

    __tablename__ = "creator_fetches"

    creator_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    job_id: Mapped[int | None] = mapped_column(Integer)
    depth: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    fetched_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
