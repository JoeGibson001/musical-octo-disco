"""Schemas for videos, metrics and sources (internal API and admin)."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

# Three 64-bit frame hashes as hex (services/reposts.py).
FINGERPRINT_PATTERN = r"^[0-9a-f]{48}$"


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


FOUND_KINDS = ("watch", "follow", "fetch", "import", "obsession")


class FoundByIn(BaseModel):
    """The importer job that found a video, and why it ran."""

    job_id: int | None = None
    kind: str = Field(max_length=16)
    label: str | None = Field(default=None, max_length=1024)
    by: str | None = Field(default=None, max_length=64)
    watch_id: int | None = None

    @field_validator("kind")
    @classmethod
    def known_kind(cls, value: str) -> str:
        return value if value in FOUND_KINDS else "import"


class FoundByItemIn(FoundByIn):
    platform: str = Field(pattern=r"^[a-z0-9_]{1,64}$")
    external_id: str = Field(min_length=1, max_length=255)


class OriginsIn(BaseModel):
    """Which job found videos registered before the importer sent it with each one."""

    items: list[FoundByItemIn] = Field(max_length=2000)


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
    found_by: FoundByIn | None = None
    # Three frames' difference hashes, for spotting reposts (services/reposts.py).
    fingerprint: str | None = Field(default=None, pattern=FINGERPRINT_PATTERN)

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


class ThumbItemIn(BaseModel):
    platform: str = Field(pattern=r"^[a-z0-9_]{1,64}$")
    external_id: str = Field(min_length=1, max_length=255)
    thumb_path: str = Field(min_length=1, max_length=1024)


class FingerprintItemIn(BaseModel):
    platform: str = Field(pattern=r"^[a-z0-9_]{1,64}$")
    external_id: str = Field(min_length=1, max_length=255)
    fingerprint: str = Field(pattern=FINGERPRINT_PATTERN)


class FingerprintsIn(BaseModel):
    """Fingerprints the importer made for videos downloaded before it sent them."""

    items: list[FingerprintItemIn] = Field(max_length=2000)


class ThumbsIn(BaseModel):
    """Thumbnails the importer made for videos that had none (a frame of the video)."""

    items: list[ThumbItemIn] = Field(max_length=2000)


class ThumbsOut(BaseModel):
    updated: int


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
    show_links: bool = True
    kind: Literal["video", "recipe", "watch", "date"] = "video"
    # Jellyfin (kind "watch"): where phones open items, and whether an API key is set.
    # The key itself is never sent back.
    link_url: str | None = None
    has_api_key: bool = False


SOURCE_SUFFIX = r"^(|/.*\{name\}.*)$"
BASE_URL = r"^https?://[^/\s]+(/[^\s]*)?$"
API_KEY = r"^[A-Za-z0-9._-]*$"


class SourceIn(BaseModel):
    """A new source (website). platform is the yt-dlp extractor key, e.g. youtube."""

    name: str = Field(min_length=1, max_length=64)
    platform: str = Field(min_length=1, max_length=64, pattern=r"^[a-z0-9_]+$")
    base_url: str = Field(max_length=255, pattern=BASE_URL)
    creator_url_suffix: str = Field(default="", max_length=255, pattern=SOURCE_SUFFIX)
    tag_url_suffix: str = Field(default="", max_length=255, pattern=SOURCE_SUFFIX)
    is_enabled: bool = True
    use_proxy: bool = True
    show_links: bool = True
    # "recipe": a recipe website; its URLs are imported as recipes (CLAUDE.md section 17).
    # "watch": a Jellyfin server's movies and series (section 22).
    kind: Literal["video", "recipe", "watch"] = "video"
    link_url: str | None = Field(default=None, max_length=255, pattern=BASE_URL)
    api_key: str | None = Field(default=None, max_length=255, pattern=API_KEY)


class SourcePatch(BaseModel):
    """Change a source. Suffixes start with / and contain {name}, or are empty (none)."""

    name: str | None = Field(default=None, min_length=1, max_length=64)
    base_url: str | None = Field(default=None, max_length=255, pattern=BASE_URL)
    creator_url_suffix: str | None = Field(default=None, max_length=255, pattern=SOURCE_SUFFIX)
    tag_url_suffix: str | None = Field(default=None, max_length=255, pattern=SOURCE_SUFFIX)
    is_enabled: bool | None = None
    use_proxy: bool | None = None
    show_links: bool | None = None
    kind: Literal["video", "recipe"] | None = None
    # Jellyfin: "" clears the link URL (phones use the base URL) or the API key.
    link_url: str | None = Field(default=None, max_length=255, pattern=r"^(|https?://\S+)$")
    api_key: str | None = Field(default=None, max_length=255, pattern=API_KEY)


class ImportIn(BaseModel):
    url: str = Field(min_length=8, max_length=2048, pattern=r"^https?://")
    limit: int | None = Field(default=None, ge=1, le=5000)


WatchKind = Literal["creator", "tag"]


class WatchIn(BaseModel):
    """A creator or tag on a source (the URL is built from its suffix), or any URL."""

    kind: Literal["creator", "tag", "url"]
    source_id: int | None = None
    name: str | None = Field(default=None, max_length=255)
    url: str | None = Field(default=None, max_length=2048, pattern=r"^https?://")
    enabled: bool = True


class FetchIn(BaseModel):
    """Fetch more of a creator (on its own source) or a tag (on the given source)."""

    kind: Literal["creator", "tag"]
    id: int
    source_id: int | None = None


class WatchPatch(BaseModel):
    enabled: bool | None = None
    label: str | None = Field(default=None, min_length=1, max_length=255)
    url: str | None = Field(default=None, min_length=8, max_length=2048, pattern=r"^https?://")


class StorageUsageOut(BaseModel):
    key: str
    label: str
    bytes: int
    files: int


class StorageDiskOut(BaseModel):
    key: str
    label: str
    total: int
    used: int
    free: int


class StorageOut(BaseModel):
    """Admin > Storage: Tastebud's media and data, and the disks they're on."""

    media: list[StorageUsageOut]
    data: list[StorageUsageOut]
    disks: list[StorageDiskOut]


class FollowedOut(BaseModel):
    """A creator the user follows."""

    id: int
    name: str
    handle: str | None
    source_id: int
    avatar_url: str
    followed_at: datetime


class FollowResultOut(BaseModel):
    creator_id: int
    following: bool
    # The importer side: the watch that keeps checking them and the job fetching their
    # latest videos now (follow), or whether their follow watch was removed (unfollow).
    watch_id: int | None = None
    job_id: int | None = None
    watch_removed: bool = False
    # Set when the importer couldn't do its part (the follow itself still counts).
    note: str | None = None
