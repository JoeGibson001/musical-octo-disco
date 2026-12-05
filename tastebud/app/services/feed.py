"""The video feed and per-video access checks.

Phase 3 version: every ready video the viewer can see, most popular first, with
optional creator / tag / source filters. Phase 4 adds the unwatched rule and the
lean towards the viewer's taste (services/ranking).
"""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import Select, or_, select
from sqlalchemy.orm import Session

from app.models import VIDEO_READY, Creator, Tag, User, Video
from app.services import visibility

FILTER_KINDS = ("creator", "tag", "source")
PAGE_SIZE = 10
MAX_PAGE_SIZE = 50


class FeedError(ValueError):
    pass


@dataclass(frozen=True)
class FeedFilter:
    kind: str
    id: int

    def __str__(self) -> str:
        return f"{self.kind}:{self.id}"


def parse_filter(raw: str | None) -> FeedFilter | None:
    """'creator:12', 'tag:3' or 'source:1'. Empty means the main feed."""
    if not raw:
        return None
    kind, _, value = raw.partition(":")
    if kind not in FILTER_KINDS or not value.isdigit():
        raise FeedError(f"Unknown filter {raw!r}.")
    return FeedFilter(kind, int(value))


def decode_cursor(cursor: str | None) -> int:
    if not cursor:
        return 0
    if not cursor.isdigit() or len(cursor) > 9:
        raise FeedError("Invalid cursor.")
    return int(cursor)


def visible_videos(rule: visibility.Rule) -> Select[tuple[Video]]:
    """Ready videos from visible sources, without hidden creators or tags."""
    return select(Video).where(
        Video.status == VIDEO_READY,
        rule.clause(Video.source_id),
        or_(Video.creator_id.is_(None), ~Video.creator.has(Creator.is_hidden.is_(True))),
        ~Video.tags.any(Tag.is_hidden.is_(True)),
    )


def feed_page(
    db: Session,
    rule: visibility.Rule,
    flt: FeedFilter | None = None,
    cursor: str | None = None,
    limit: int = PAGE_SIZE,
) -> tuple[list[Video], str | None]:
    offset = decode_cursor(cursor)
    limit = max(1, min(limit, MAX_PAGE_SIZE))
    query = visible_videos(rule)
    if flt is not None:
        if flt.kind == "creator":
            query = query.where(Video.creator_id == flt.id)
        elif flt.kind == "tag":
            query = query.where(Video.tags.any(Tag.id == flt.id))
        else:
            query = query.where(Video.source_id == flt.id)
    query = query.order_by(
        Video.popularity.desc().nulls_last(),
        Video.view_count.desc().nulls_last(),
        Video.id.desc(),
    )
    rows = list(db.scalars(query.offset(offset).limit(limit + 1)))
    next_cursor = str(offset + limit) if len(rows) > limit else None
    return rows[:limit], next_cursor


def viewable_video(db: Session, user: User | None, video_id: int) -> Video | None:
    """The video if this viewer may open it (page, file or thumbnail), else None.

    Admins can open any video (the media library needs that). Everyone else needs
    a ready video from a source their visibility rule allows.
    """
    video = db.get(Video, video_id)
    if video is None:
        return None
    if user is not None and user.is_admin:
        return video
    if video.status != VIDEO_READY:
        return None
    if not visibility.rule_for(db, user).allows(video.source_id):
        return None
    return video
