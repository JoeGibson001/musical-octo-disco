"""The video feed and per-video access checks (CLAUDE.md section 6).

Main feed: unwatched videos the viewer can see, ranked by popularity with a
slight lean towards their taste. Paging works by exclusion: the client sends the
ids it already has, so videos watched in the meantime never shift the pages.
Guests get popularity order only (their watched list lives in the browser,
which adds recent ones to the exclusions).

Filtered feeds (creator, tag, source) show watched videos too, most popular
first, paged with an offset cursor.
"""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import Select, or_, select
from sqlalchemy.orm import Session

from app.config import Settings
from app.models import VIDEO_READY, Creator, Tag, User, Video, video_tags
from app.services import ranking, scoring, verdicts, visibility

FILTER_KINDS = ("creator", "tag", "source")
PAGE_SIZE = 10
MAX_PAGE_SIZE = 50
MAX_EXCLUDE = 500
# The main feed re-ranks this many of the most popular unwatched videos. With a
# preference weight of 0.2 nothing further down could climb into the top page.
CANDIDATES = 400
MORE = "more"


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
    if not cursor or cursor == MORE:
        return 0
    if not cursor.isdigit() or len(cursor) > 9:
        raise FeedError("Invalid cursor.")
    return int(cursor)


def parse_exclude(raw: str | None) -> set[int]:
    """'1,2,3' -> {1, 2, 3}. At most MAX_EXCLUDE ids (the most recent ones win)."""
    if not raw:
        return set()
    parts = [p for p in raw.split(",") if p.strip()]
    if not all(p.strip().isdigit() and len(p.strip()) <= 9 for p in parts):
        raise FeedError("exclude must be a comma separated list of video ids.")
    return {int(p) for p in parts[-MAX_EXCLUDE:]}


def visible_videos(rule: visibility.Rule) -> Select[tuple[Video]]:
    """Ready videos from visible sources, without hidden creators or tags."""
    return select(Video).where(
        Video.status == VIDEO_READY,
        rule.clause(Video.source_id),
        or_(Video.creator_id.is_(None), ~Video.creator.has(Creator.is_hidden.is_(True))),
        ~Video.tags.any(Tag.is_hidden.is_(True)),
    )


_POPULAR_FIRST = (
    Video.popularity.desc().nulls_last(),
    Video.view_count.desc().nulls_last(),
    Video.id.desc(),
)


def main_feed(
    db: Session,
    user: User | None,
    rule: visibility.Rule,
    settings: Settings,
    exclude: set[int] | None = None,
    limit: int = PAGE_SIZE,
) -> tuple[list[Video], str | None]:
    limit = max(1, min(limit, MAX_PAGE_SIZE))
    query = visible_videos(rule)
    if exclude:
        query = query.where(Video.id.not_in(exclude))

    if user is None:
        rows = list(db.scalars(query.order_by(*_POPULAR_FIRST).limit(limit + 1)))
        return rows[:limit], MORE if len(rows) > limit else None

    query = query.where(Video.id.not_in(verdicts.watched_video_ids(user.id, settings)))
    candidates = list(db.scalars(query.order_by(*_POPULAR_FIRST).limit(CANDIDATES)))
    if not candidates:
        return [], None
    taste = scoring.load_taste(db, user.id)
    tag_ids: dict[int, list[int]] = {v.id: [] for v in candidates}
    for video_id, tag_id in db.execute(
        select(video_tags.c.video_id, video_tags.c.tag_id).where(video_tags.c.video_id.in_(tag_ids))
    ):
        tag_ids[video_id].append(tag_id)

    def score(video: Video) -> float:
        pref = taste.video_preference(video.creator_id, tag_ids[video.id])
        return ranking.rank(video.popularity, pref, settings.preference_weight)

    ranked = sorted(candidates, key=lambda v: (-score(v), v.id))
    more = len(candidates) > limit
    return ranked[:limit], MORE if more else None


def filtered_feed(
    db: Session,
    rule: visibility.Rule,
    flt: FeedFilter,
    cursor: str | None = None,
    limit: int = PAGE_SIZE,
) -> tuple[list[Video], str | None]:
    offset = decode_cursor(cursor)
    limit = max(1, min(limit, MAX_PAGE_SIZE))
    query = visible_videos(rule)
    if flt.kind == "creator":
        query = query.where(Video.creator_id == flt.id)
    elif flt.kind == "tag":
        query = query.where(Video.tags.any(Tag.id == flt.id))
    else:
        query = query.where(Video.source_id == flt.id)
    rows = list(db.scalars(query.order_by(*_POPULAR_FIRST).offset(offset).limit(limit + 1)))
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
