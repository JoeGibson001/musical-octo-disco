"""Schemas for videos, metrics and sources (internal API and admin)."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


def _aware(value: datetime | None) -> datetime | None:
    if value is not None and value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value


class MetricsIn(BaseModel):
    view_count: int | None = Field(default=None, ge=0)
    like_count: int | None = Field(default=None, ge=0)
    comment_count: int | None = Field(default=None, ge=0)
    repost_count: int | None = Field(default=None, ge=0)
    fetched_at: datetime | None = None

    @field_validator("fetched_at")
    @classmethod
    def ensure_aware_fetched(cls, value: datetime | None) -> datetime | None:
        return _aware(value)

    def is_empty(self) -> bool:
        return all(
            v is None
            for v in (self.view_count, self.like_count, self.comment_count, self.repost_count)
        )


class CreatorIn(BaseModel):
    name: str = Field(max_length=255)
    handle: str | None = Field(default=None, max_length=255)
    external_id: str | None = Field(default=None, max_length=255)
    url: str | None = Field(default=None, max_length=1024)
    follower_count: int | None = Field(default=None, ge=0)
    # Profile picture, relative to the media root: avatars/<platform>/<creator>.jpg
    avatar_path: str | None = Field(default=None, max_length=1024)


class CreatorAvatarIn(BaseModel):
    """The importer saved a profile picture for a creator it already registered."""

    platform: str = Field(pattern=r"^[a-z0-9_]{1,64}$")
    creator: CreatorIn


class CreatorAvatarOut(BaseModel):
    updated: bool


class VideoIn(BaseModel):
    """A downloaded video, sent by the importer. Paths are relative to the media root."""

    platform: str = Field(pattern=r"^[a-z0-9_]{1,64}$")
    external_id: str = Field(min_length=1, max_length=255)
    title: str = Field(default="", max_length=1024)
    description: str = ""
    original_url: str = Field(max_length=2048)
    creator: CreatorIn | None = None
    tags: list[str] = Field(default_factory=list, max_length=500)
    duration_s: float | None = None
    width: int | None = None
    height: int | None = None
    file_path: str = Field(max_length=1024)
    thumb_path: str | None = Field(default=None, max_length=1024)
    metadata_path: str | None = Field(default=None, max_length=1024)
    published_at: datetime | None = None
    metrics: MetricsIn | None = None

    @field_validator("published_at")
    @classmethod
    def ensure_aware_published(cls, value: datetime | None) -> datetime | None:
        return _aware(value)


class VideoRegisteredOut(BaseModel):
    id: int
    created: bool


class MetricsItemIn(MetricsIn):
    platform: str = Field(pattern=r"^[a-z0-9_]{1,64}$")
    external_id: str = Field(min_length=1, max_length=255)


class MetricsBulkIn(BaseModel):
    items: list[MetricsItemIn] = Field(max_length=2000)


class MetricsBulkOut(BaseModel):
    updated: int
    missing: list[str]


class SourceOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    platform: str
    base_url: str
    creator_url_suffix: str
    tag_url_suffix: str
    is_enabled: bool
    use_proxy: bool = True


class SourcePatch(BaseModel):
    """Change a source. (Phase 7 adds the name, URLs and suffixes.)"""

    use_proxy: bool | None = None


class ImportIn(BaseModel):
    url: str = Field(min_length=8, max_length=2048, pattern=r"^https?://")
    limit: int | None = Field(default=None, ge=1, le=500)


WatchKind = Literal["creator", "tag"]


class WatchIn(BaseModel):
    """A creator or tag on a source (the URL is built from its suffix), or any URL."""

    kind: Literal["creator", "tag", "url"]
    source_id: int | None = None
    name: str | None = Field(default=None, max_length=255)
    url: str | None = Field(default=None, max_length=2048, pattern=r"^https?://")
    enabled: bool = True


class WatchPatch(BaseModel):
    enabled: bool | None = None
    label: str | None = Field(default=None, min_length=1, max_length=255)
