"""Registering videos from the importer, tags, creators and metrics."""

from __future__ import annotations

from collections.abc import Iterable
from datetime import datetime
from pathlib import PurePosixPath

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import utcnow
from app.models import (
    VIDEO_MISSING,
    VIDEO_READY,
    Creator,
    Source,
    Tag,
    TagAlias,
    Video,
    VideoMetrics,
)
from app.schemas.media import (
    CreatorIn,
    FingerprintItemIn,
    FoundByIn,
    FoundByItemIn,
    MetricsIn,
    MetricsItemIn,
    ThumbItemIn,
    VideoIn,
)
from app.services import ranking, reposts
from app.services.sources import ensure_source, get_source_by_platform

TAG_MAX_LENGTH = 100


class MediaError(ValueError):
    """Bad input from the importer. The message is safe to return."""


def normalise_tag(raw: str) -> str | None:
    """Lowercase, trim, drop a leading #, collapse spaces."""
    tag = " ".join(raw.strip().lstrip("#").split()).lower()[:TAG_MAX_LENGTH].strip()
    return tag or None


def normalise_tags(raw_tags: Iterable[str]) -> list[str]:
    seen: dict[str, None] = {}
    for raw in raw_tags:
        tag = normalise_tag(raw)
        if tag:
            seen.setdefault(tag, None)
    return list(seen)


def safe_media_path(path: str | None) -> str | None:
    """Paths must stay inside the media root: relative, no '..'."""
    if path is None:
        return None
    clean = path.strip()
    pure = PurePosixPath(clean)
    if not clean or pure.is_absolute() or ".." in pure.parts or "\\" in clean:
        raise MediaError(f"Invalid media path: {path!r}")
    return str(pure)


def tags_by_name(db: Session, names: list[str]) -> dict[str, Tag]:
    """The tag for each (normalised) name, made if needed. A name merged into another tag
    (a merge rule in tag_aliases) gives that tag, so several names can share one."""
    if not names:
        return {}
    aliased = {
        name: tag
        for name, tag in db.execute(
            select(TagAlias.name, Tag)
            .join(Tag, Tag.id == TagAlias.tag_id)
            .where(TagAlias.name.in_(names))
        ).tuples()
    }
    existing = {t.name: t for t in db.scalars(select(Tag).where(Tag.name.in_(names)))}
    found: dict[str, Tag] = {}
    for name in names:
        tag = aliased.get(name) or existing.get(name)
        if tag is None:
            tag = Tag(name=name)
            db.add(tag)
            existing[name] = tag
        found[name] = tag
    return found


def get_or_create_tags(db: Session, names: list[str]) -> list[Tag]:
    """The tags for these names, in order, each once (merge rules applied)."""
    tags: list[Tag] = []
    for tag in tags_by_name(db, names).values():
        if not any(tag is t for t in tags):
            tags.append(tag)
    return tags


def find_creator(db: Session, source: Source, data: CreatorIn) -> Creator | None:
    """Match on external id, then handle, then name (within the source)."""
    handle = data.handle.lstrip("@") if data.handle else None
    for column, value in (
        (Creator.external_id, data.external_id),
        (Creator.handle, handle),
        (Creator.name, data.name),
    ):
        if value:
            creator = db.scalar(
                select(Creator).where(Creator.source_id == source.id, column == value).limit(1)
            )
            if creator is not None:
                return creator
    return None


def upsert_creator(db: Session, source: Source, data: CreatorIn) -> Creator:
    """Match on external id, then handle, then name (within the source)."""
    handle = data.handle.lstrip("@") if data.handle else None
    avatar_path = safe_media_path(data.avatar_path)
    creator = find_creator(db, source, data)
    if creator is None:
        creator = Creator(source_id=source.id, name=data.name)
        db.add(creator)
    creator.name = data.name or creator.name
    creator.handle = handle or creator.handle
    creator.external_id = data.external_id or creator.external_id
    creator.url = data.url or creator.url
    if data.follower_count is not None:
        creator.follower_count = data.follower_count
    creator.avatar_path = avatar_path or creator.avatar_path
    db.flush()
    return creator


def set_creator_avatar(db: Session, platform: str, data: CreatorIn) -> bool:
    """Record a profile picture for an existing creator. False if there is no such creator."""
    avatar_path = safe_media_path(data.avatar_path)
    if not avatar_path:
        raise MediaError("avatar_path is required.")
    source = get_source_by_platform(db, platform)
    creator = find_creator(db, source, data) if source is not None else None
    if creator is None:
        return False
    creator.avatar_path = avatar_path
    db.commit()
    return True


def apply_metrics(db: Session, video: Video, metrics: MetricsIn) -> bool:
    """Store a metrics reading and, if it is the newest, copy it onto the video."""
    if metrics.is_empty():
        return False
    fetched_at: datetime = metrics.fetched_at or utcnow()
    db.add(
        VideoMetrics(
            video_id=video.id,
            view_count=metrics.view_count,
            like_count=metrics.like_count,
            comment_count=metrics.comment_count,
            repost_count=metrics.repost_count,
            fetched_at=fetched_at,
        )
    )
    if video.metrics_fetched_at is None or fetched_at >= video.metrics_fetched_at:
        for field in ("view_count", "like_count", "comment_count", "repost_count"):
            value = getattr(metrics, field)
            if value is not None:
                setattr(video, field, value)
        video.metrics_fetched_at = fetched_at
    return True


def register_video(db: Session, data: VideoIn) -> tuple[Video, bool]:
    """Create or update a video from the importer. Idempotent on platform + external_id."""
    file_path = safe_media_path(data.file_path)
    thumb_path = safe_media_path(data.thumb_path)
    metadata_path = safe_media_path(data.metadata_path)

    source = ensure_source(db, data.platform, data.original_url)
    creator = upsert_creator(db, source, data.creator) if data.creator else None

    video = db.scalar(
        select(Video).where(Video.platform == data.platform, Video.external_id == data.external_id)
    )
    created = video is None
    if video is None:
        video = Video(platform=data.platform, external_id=data.external_id, imported_at=utcnow())
        db.add(video)

    video.source_id = source.id
    video.creator_id = creator.id if creator else video.creator_id
    video.title = data.title
    video.description = data.description
    video.original_url = data.original_url
    video.file_path = file_path or ""
    video.thumb_path = thumb_path
    video.metadata_path = metadata_path
    video.duration_s = data.duration_s
    video.width = data.width
    video.height = data.height
    video.published_at = data.published_at
    if created or video.status == VIDEO_MISSING:
        video.status = VIDEO_READY
    video.tags = get_or_create_tags(db, normalise_tags(data.tags))
    db.flush()

    if data.found_by is not None:
        set_found_by(video, data.found_by)
    if data.metrics is not None:
        apply_metrics(db, video, data.metrics)
    reposts.set_fingerprint(db, video, data.fingerprint)
    db.commit()
    ranking.recompute_popularity(db, [video.source_id])
    return video, created


def fill_fingerprints(db: Session, items: list[FingerprintItemIn]) -> int:
    """Fingerprints for videos registered before the importer sent them."""
    updated = 0
    for item in items:
        video = db.scalar(
            select(Video).where(
                Video.platform == item.platform, Video.external_id == item.external_id
            )
        )
        if video is not None and video.fingerprint != item.fingerprint:
            reposts.set_fingerprint(db, video, item.fingerprint)
            updated += 1
    db.commit()
    return updated


def set_found_by(video: Video, found: FoundByIn) -> bool:
    """Record which job found the video, only if nothing is recorded yet (the first job
    to download it found it; later re-downloads don't change that)."""
    if video.found_kind is not None:
        return False
    video.found_job_id = found.job_id
    video.found_kind = found.kind
    video.found_label = found.label
    video.found_by_user = found.by
    return True


def fill_found_by(db: Session, items: list[FoundByItemIn]) -> int:
    """Bulk version for videos registered before the importer sent it."""
    updated = 0
    for item in items:
        video = db.scalar(
            select(Video).where(
                Video.platform == item.platform, Video.external_id == item.external_id
            )
        )
        if video is not None and set_found_by(video, item):
            updated += 1
    db.commit()
    return updated


def update_metrics(db: Session, items: list[MetricsItemIn]) -> tuple[int, list[str]]:
    """Bulk metrics refresh. Returns (updated count, 'platform:id' keys not found)."""
    updated = 0
    missing: list[str] = []
    sources: set[int] = set()
    for item in items:
        video = db.scalar(
            select(Video).where(
                Video.platform == item.platform, Video.external_id == item.external_id
            )
        )
        if video is None:
            missing.append(f"{item.platform}:{item.external_id}")
            continue
        if apply_metrics(db, video, item):
            updated += 1
            sources.add(video.source_id)
    db.commit()
    ranking.recompute_popularity(db, sources)
    return updated, missing


def fallback_avatar_thumb(db: Session, creator_id: int) -> str | None:
    """For a creator with no profile picture: the thumbnail of their most popular video.

    Most popular on the source site (popularity, then views), among their ready
    videos that have a thumbnail.
    """
    query = (
        select(Video.thumb_path)
        .where(
            Video.creator_id == creator_id,
            Video.status == VIDEO_READY,
            Video.thumb_path.is_not(None),
        )
        .order_by(
            Video.popularity.desc().nulls_last(),
            Video.view_count.desc().nulls_last(),
            Video.id,
        )
        .limit(1)
    )
    return db.scalar(query)


def fill_missing_thumbs(db: Session, items: list[ThumbItemIn]) -> int:
    """Set thumb_path on videos that have none (the importer made one from a frame).

    Only touches thumb_path, so admin edits to titles and tags stay as they are.
    """
    updated = 0
    for item in items:
        path = safe_media_path(item.thumb_path)
        video = db.scalar(
            select(Video).where(
                Video.platform == item.platform, Video.external_id == item.external_id
            )
        )
        if video is None or video.thumb_path:
            continue
        video.thumb_path = path
        updated += 1
    db.commit()
    return updated
