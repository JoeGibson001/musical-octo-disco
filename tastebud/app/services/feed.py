"""The video feed and per-video access checks (CLAUDE.md section 6).

Main feed: unwatched videos the viewer can see, ranked by popularity with a
slight lean towards their taste. Paging works by exclusion: the client sends the
ids it already has, so videos watched in the meantime never shift the pages.
Guests get popularity order only (their watched list lives in the browser,
which adds recent ones to the exclusions).

Filtered feeds show watched videos too, paged with an offset cursor:

- creator, tag, source, mood: most popular first
- collection: shuffled (or as its settings say)
- search: a creator and/or tags, all of them on it; only unwatched ones by default
- disliked, history: most recent first (history = watched videos)
- like:<video id> (More like this): videos sharing the most (and rarest) tags with it,
  or its creator, unwatched ones first; paged by exclusion
- following: unwatched videos from creators you follow, from the last FOLLOW.fresh_days,
  newest first; paged by exclusion

Feeds of things you haven't seen show a repost (the same clip uploaded again) once,
and not again after you've seen one of them (services/reposts.py).

Collections, moods, disliked and history belong to a user, so guests can't open
them. A creator or tag the user hid on the Taste screen leaves the main feed and
moods, but not their lists or a feed they opened on purpose.
"""

from __future__ import annotations

import math
import random
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from sqlalchemy import Select, case, func, or_, select
from sqlalchemy.orm import Session

from app.config import Settings
from app.db import utcnow
from app.models import (
    DISLIKE,
    VIDEO_READY,
    Collection,
    CollectionItem,
    Creator,
    Follow,
    Mood,
    Tag,
    User,
    Verdict,
    Video,
    View,
    video_tags,
)
from app.services import (
    collections,
    follows,
    moods,
    ranking,
    reposts,
    scoring,
    taste,
    verdicts,
    visibility,
)

ID_KINDS = ("creator", "tag", "source", "collection", "mood")
# Search: a creator and/or tags, every one of them on the video ('search:c12,t3,t5').
# Only unwatched videos (unjudged recipes) unless it ends ',all'.
SEARCH = "search"
MAX_SEARCH_TAGS = 10
HISTORY_KINDS = ("disliked", "history")
# Recipe feeds only: recipes you and a linked account both like, and ones they like
# that you haven't judged yet (the id is the other user's).
LINK_KINDS = ("match", "partner")
# Video feed only: More like this (like:<video id>) and New from people you follow.
LIKE = "like"
FOLLOWING = "following"
VIDEO_KINDS = (LIKE, FOLLOWING)
NO_ID_KINDS = (*HISTORY_KINDS, FOLLOWING)
PERSONAL_KINDS = ("collection", "mood", *HISTORY_KINDS, *LINK_KINDS, FOLLOWING)
# More like this: the videos sharing the most tags with it, plus its creator's most
# popular, are ranked by how alike they are, with a little popularity.
LIKE_TAG_CANDIDATES = 300
LIKE_CREATOR_CANDIDATES = 100
LIKE_CREATOR_WEIGHT = 0.5  # the same creator counts as half of all its tags
LIKE_POPULARITY_WEIGHT = 0.25
# Most new videos from people you follow counted on the landing page.
FOLLOWING_COUNT_MAX = 99
PAGE_SIZE = 10
MAX_PAGE_SIZE = 50
MAX_EXCLUDE = 500
# The main feed re-ranks this many of the most popular unwatched videos. With a
# preference weight of 0.2 nothing further down could climb into the top page.
CANDIDATES = 400
# Plus up to this many of the newest unwatched videos of creators the viewer follows,
# so their new videos can reach the top even when they aren't popular yet.
FOLLOWED_CANDIDATES = 100
# Go deeper (experimental): up to this many of the mood's most popular unwatched videos
# join the candidates, so the mood can take over the feed.
DEEPER_CANDIDATES = 200
MORE = "more"


class FeedError(ValueError):
    pass


class FeedNotFoundError(LookupError):
    """The filter names something this viewer doesn't have (or a guest asked for a list)."""


@dataclass(frozen=True)
class FeedFilter:
    """id: the creator, tag, source... For search, id is the creator (0 for none), tags
    the tags (all of them must be on it) and everything: watched ones too."""

    kind: str
    id: int
    tags: tuple[int, ...] = ()
    everything: bool = False

    def __str__(self) -> str:
        if self.kind in NO_ID_KINDS:
            return self.kind
        if self.kind == SEARCH:
            parts = [f"c{self.id}"] if self.id else []
            parts += [f"t{t}" for t in self.tags]
            if self.everything:
                parts.append("all")
            return f"{SEARCH}:{','.join(parts)}"
        return f"{self.kind}:{self.id}"


# How a collection or mood feed is shown (stored on it, or overridden per request).
SORT_ADDED = "added"  # collections only: recently added first
SORT_POPULAR = "popular"
SORT_NEWEST = "newest"  # published on the source site, newest first
SORT_OLDEST = "oldest"
SORT_SHUFFLE = "shuffle"
SORTS = (SORT_ADDED, SORT_POPULAR, SORT_NEWEST, SORT_OLDEST, SORT_SHUFFLE)
VIEW_KINDS = ("collection", "mood")
DEFAULT_SORT = {
    "collection": SORT_SHUFFLE,
    "mood": SORT_POPULAR,
    SEARCH: SORT_POPULAR,
    "creator": SORT_POPULAR,
    "tag": SORT_POPULAR,
    "source": SORT_POPULAR,
}
# Creator, tag and source feeds take a sort when asked (the creator page: newest).
SORTABLE_KINDS = ("creator", "tag", "source")
_SHUFFLE_MULTIPLIER = 2654435761
_SHUFFLE_MODULUS = 4294967291


@dataclass(frozen=True)
class FeedView:
    """sort: one of SORTS. new_only: only unwatched videos (unjudged recipes), paged by
    exclusion like the main feed. seed: the shuffle order (the client picks one per
    visit, so the order stays put while paging)."""

    sort: str
    new_only: bool = False
    seed: int = 0


def resolve_view(
    kind: str,
    stored_sort: str | None,
    stored_new_only: bool,
    sort: str | None = None,
    new_only: bool | None = None,
    seed: int = 0,
) -> FeedView:
    """The view for a collection or mood feed: request values win over stored ones."""
    chosen = sort or stored_sort or DEFAULT_SORT[kind]
    if chosen not in SORTS:
        raise FeedError(f"Unknown sort {chosen!r}.")
    if chosen == SORT_ADDED and kind != "collection":
        chosen = SORT_POPULAR
    return FeedView(chosen, stored_new_only if new_only is None else new_only, seed)


def view_order(
    view: FeedView,
    id_column: Any,
    popularity: Any,
    published: Any,
    added: Any = None,
) -> tuple[Any, ...]:
    """ORDER BY for a view, on the given columns (videos or recipes)."""
    if view.sort == SORT_ADDED and added is not None:
        return (added.desc(), id_column.desc())
    if view.sort == SORT_NEWEST:
        return (published.desc().nulls_last(), id_column.desc())
    if view.sort == SORT_OLDEST:
        return (published.asc().nulls_last(), id_column.asc())
    if view.sort == SORT_SHUFFLE:
        seed = abs(view.seed) % _SHUFFLE_MODULUS
        mixed = ((id_column + seed) * _SHUFFLE_MULTIPLIER) % _SHUFFLE_MODULUS
        return (mixed, id_column)
    return (popularity.desc().nulls_last(), id_column.desc())


def parse_filter(raw: str | None, extra_kinds: tuple[str, ...] = ()) -> FeedFilter | None:
    """'creator:12', 'tag:3', 'source:1', 'collection:4', 'mood:2', 'search:c12,t3',
    'disliked' or 'history'. Empty means the main feed. extra_kinds: more id kinds this feed takes
    (the recipe feed: LINK_KINDS)."""
    if not raw:
        return None
    if raw in HISTORY_KINDS or (raw in NO_ID_KINDS and raw in extra_kinds):
        return FeedFilter(raw, 0)
    kind, _, value = raw.partition(":")
    if kind == SEARCH:
        return _parse_search(raw, value)
    id_kinds = (*ID_KINDS, *(k for k in extra_kinds if k not in NO_ID_KINDS))
    if kind not in id_kinds or not value.isdigit() or len(value) > 9:
        raise FeedError(f"Unknown filter {raw!r}.")
    return FeedFilter(kind, int(value))


def _parse_search(raw: str, value: str) -> FeedFilter:
    """'c12,t3,t5' (and ',all'): at most one creator, at least one of anything."""
    creator = 0
    tags: list[int] = []
    everything = False
    for part in value.split(","):
        if part == "all":
            everything = True
            continue
        kind, number = part[:1], part[1:]
        if kind not in ("c", "t") or not number.isdigit() or len(number) > 9 or not int(number):
            raise FeedError(f"Unknown filter {raw!r}.")
        if kind == "c":
            if creator and creator != int(number):
                raise FeedError("Search for one creator at a time.")
            creator = int(number)
        elif int(number) not in tags:
            tags.append(int(number))
    if not creator and not tags:
        raise FeedError(f"Unknown filter {raw!r}.")
    if len(tags) > MAX_SEARCH_TAGS:
        raise FeedError(f"Search for at most {MAX_SEARCH_TAGS} tags.")
    return FeedFilter(SEARCH, creator, tuple(tags), everything)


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
    deeper: tuple[Mood, float] | None = None,
    rng: random.Random | None = None,
) -> tuple[list[Video], str | None]:
    """deeper (experimental Go deeper): a mood and its share of the page, 0 to 1. Each
    place on the page goes to the mood's best video with that chance, else to the best of
    the rest; when one side runs out the other fills the page."""
    limit = max(1, min(limit, MAX_PAGE_SIZE))
    query = visible_videos(rule)
    if exclude:
        query = query.where(Video.id.not_in(exclude))

    if exclude:
        query = query.where(reposts.unseen_clause(exclude))

    if user is None:
        rows = reposts.once(db.scalars(query.order_by(*_POPULAR_FIRST).limit(limit * 2 + 2)))
        return rows[:limit], MORE if len(rows) > limit else None

    watched = verdicts.watched_video_ids(user.id, settings)
    query = query.where(
        Video.id.not_in(watched),
        reposts.unseen_clause(watched),
        taste.not_hidden_by(user.id),
    )
    candidates = list(db.scalars(query.order_by(*_POPULAR_FIRST).limit(CANDIDATES)))
    followed = follows.followed_ids(db, user.id)
    if followed:
        have = {v.id for v in candidates}
        newest = func.coalesce(Video.published_at, Video.imported_at).desc()
        candidates += [
            v
            for v in db.scalars(
                query.where(Video.creator_id.in_(followed))
                .order_by(newest, Video.id.desc())
                .limit(FOLLOWED_CANDIDATES)
            )
            if v.id not in have
        ]
    if deeper is not None:
        have = {v.id for v in candidates}
        candidates += [
            v
            for v in db.scalars(
                query.where(moods.clause(deeper[0]))
                .order_by(*_POPULAR_FIRST)
                .limit(DEEPER_CANDIDATES)
            )
            if v.id not in have
        ]
    if not candidates:
        return [], None
    likes = scoring.load_taste(db, user.id)
    tag_ids: dict[int, list[int]] = {v.id: [] for v in candidates}
    for video_id, tag_id in db.execute(
        select(video_tags.c.video_id, video_tags.c.tag_id).where(video_tags.c.video_id.in_(tag_ids))
    ):
        tag_ids[video_id].append(tag_id)

    now = utcnow()

    def score(video: Video) -> float:
        pref = likes.video_preference(video.creator_id, tag_ids[video.id])
        if video.creator_id in followed:
            published = video.published_at or video.imported_at
            return ranking.followed_rank(
                video.popularity, pref, settings.preference_weight, published, now
            )
        return ranking.rank(video.popularity, pref, settings.preference_weight)

    ranked = reposts.once(sorted(candidates, key=lambda v: (-score(v), v.id)))
    more = len(ranked) > limit
    if deeper is None:
        return ranked[:limit], MORE if more else None
    mood, share = deeper
    inside = in_mood_ids(db, mood, [v.id for v in ranked])
    mood_videos = [v for v in ranked if v.id in inside]
    others = [v for v in ranked if v.id not in inside]
    rng = rng or random.Random()
    page: list[Video] = []
    while len(page) < limit and (mood_videos or others):
        take_mood = bool(mood_videos) and (not others or rng.random() < share)
        page.append((mood_videos if take_mood else others).pop(0))
    return page, MORE if more else None


def in_mood_ids(db: Session, mood: Mood, ids: list[int]) -> set[int]:
    """Which of these videos are in the mood."""
    if not ids:
        return set()
    return set(db.scalars(select(Video.id).where(Video.id.in_(ids), moods.clause(mood))))


def filtered_feed(
    db: Session,
    user: User | None,
    rule: visibility.Rule,
    flt: FeedFilter,
    settings: Settings,
    cursor: str | None = None,
    limit: int = PAGE_SIZE,
    view: FeedView | None = None,
    exclude: set[int] | None = None,
) -> tuple[list[Video], str | None]:
    """view (collections and moods): its sort, and with new_only just unwatched videos,
    paged by exclusion (next_cursor MORE: send the ids you have as exclude)."""
    offset = decode_cursor(cursor)
    limit = max(1, min(limit, MAX_PAGE_SIZE))
    if flt.kind in PERSONAL_KINDS and user is None:
        raise FeedNotFoundError
    if flt.kind == LIKE:
        return like_feed(db, user, rule, flt.id, settings, exclude or set(), limit)
    if flt.kind == FOLLOWING:
        assert user is not None
        return following_feed(db, user, rule, settings, exclude or set(), limit)
    query = visible_videos(rule)
    order: tuple[Any, ...] = _POPULAR_FIRST
    if view is not None:
        order = view_order(view, Video.id, Video.popularity, Video.published_at)
    if flt.kind == "creator":
        query = query.where(Video.creator_id == flt.id)
    elif flt.kind == "tag":
        query = query.where(Video.tags.any(Tag.id == flt.id))
    elif flt.kind == "source":
        query = query.where(Video.source_id == flt.id)
    elif flt.kind == SEARCH:
        if flt.id:
            query = query.where(Video.creator_id == flt.id)
        for tag_id in flt.tags:
            query = query.where(Video.tags.any(Tag.id == tag_id))
    elif flt.kind == "collection":
        assert user is not None
        try:
            collection = collections.get_owned(db, user.id, flt.id)
        except collections.CollectionNotFoundError:
            raise FeedNotFoundError from None
        query = query.join(CollectionItem, CollectionItem.video_id == Video.id).where(
            CollectionItem.collection_id == collection.id
        )
        if view is None:
            order = (CollectionItem.added_at.desc(), Video.id.desc())
        else:
            order = view_order(
                view, Video.id, Video.popularity, Video.published_at, CollectionItem.added_at
            )
    elif flt.kind == "mood":
        assert user is not None
        try:
            mood = moods.get_owned(db, user.id, flt.id)
        except moods.MoodNotFoundError:
            raise FeedNotFoundError from None
        query = query.where(moods.clause(mood), taste.not_hidden_by(user.id))
    elif flt.kind == "disliked":
        assert user is not None
        query = query.join(Verdict, Verdict.video_id == Video.id).where(
            Verdict.user_id == user.id, Verdict.value == DISLIKE
        )
        order = (Verdict.updated_at.desc(), Video.id.desc())
    else:  # history
        assert user is not None
        query = (
            query.where(Video.id.in_(verdicts.watched_video_ids(user.id, settings)))
            .outerjoin(View, (View.video_id == Video.id) & (View.user_id == user.id))
            .outerjoin(Verdict, (Verdict.video_id == Video.id) & (Verdict.user_id == user.id))
        )
        seen = func.max(
            func.coalesce(View.last_viewed_at, Verdict.updated_at),
            func.coalesce(Verdict.updated_at, View.last_viewed_at),
        )
        order = (seen.desc(), Video.id.desc())
    if view is not None and view.new_only:
        # Guests (search only): what they've watched is in the browser, sent as exclude.
        if user is not None:
            watched = verdicts.watched_video_ids(user.id, settings)
            query = query.where(Video.id.not_in(watched), reposts.unseen_clause(watched))
        if exclude:
            query = query.where(Video.id.not_in(exclude), reposts.unseen_clause(exclude))
        rows = reposts.once(db.scalars(query.order_by(*order).limit(limit * 2 + 2)))
        return rows[:limit], MORE if len(rows) > limit else None
    rows = list(db.scalars(query.order_by(*order).offset(offset).limit(limit + 1)))
    next_cursor = str(offset + limit) if len(rows) > limit else None
    return rows[:limit], next_cursor


def like_feed(
    db: Session,
    user: User | None,
    rule: visibility.Rule,
    video_id: int,
    settings: Settings,
    exclude: set[int],
    limit: int = PAGE_SIZE,
) -> tuple[list[Video], str | None]:
    """More like this: videos sharing tags with the video (rarer tags count for more) or
    made by its creator, the most alike first, then by popularity; unwatched ones before
    watched ones, never disliked ones or reposts of it. Paged by exclusion."""
    limit = max(1, min(limit, MAX_PAGE_SIZE))
    video = db.get(Video, video_id)
    if video is None or video.status != VIDEO_READY or not rule.allows(video.source_id):
        raise FeedNotFoundError
    seen = exclude | {video.id}
    query = visible_videos(rule).where(Video.id.not_in(seen), reposts.unseen_clause(seen))
    watched: set[int] = set()
    if user is not None:
        disliked = select(Verdict.video_id).where(
            Verdict.user_id == user.id, Verdict.value == DISLIKE
        )
        query = query.where(Video.id.not_in(disliked), taste.not_hidden_by(user.id))

    weights = _tag_weights(db, [t.id for t in video.tags if not t.is_hidden])
    shared: dict[int, float] = {}
    if weights:
        total = func.sum(case(weights, value=video_tags.c.tag_id, else_=0.0))
        shared = {
            vid: float(score)
            for vid, score in db.execute(
                select(video_tags.c.video_id, total)
                .where(video_tags.c.tag_id.in_(weights), video_tags.c.video_id.not_in(seen))
                .group_by(video_tags.c.video_id)
                .order_by(total.desc(), video_tags.c.video_id.desc())
                .limit(LIKE_TAG_CANDIDATES)
            )
        }
    ids = set(shared)
    if video.creator_id is not None:
        ids |= set(
            db.scalars(
                select(Video.id)
                .where(Video.creator_id == video.creator_id, Video.id.not_in(seen))
                .order_by(*_POPULAR_FIRST)
                .limit(LIKE_CREATOR_CANDIDATES)
            )
        )
    if not ids:
        return [], None
    candidates = list(db.scalars(query.where(Video.id.in_(ids))))
    if user is not None:
        watched = set(
            db.scalars(
                select(Video.id).where(
                    Video.id.in_([v.id for v in candidates]),
                    Video.id.in_(verdicts.watched_video_ids(user.id, settings)),
                )
            )
        )
    full = sum(weights.values()) or 1.0

    def alike(v: Video) -> float:
        score = shared.get(v.id, 0.0) / full
        if video.creator_id is not None and v.creator_id == video.creator_id:
            score += LIKE_CREATOR_WEIGHT
        return score + LIKE_POPULARITY_WEIGHT * (v.popularity or 0.0)

    ranked = reposts.once(sorted(candidates, key=lambda v: (v.id in watched, -alike(v), v.id)))
    return ranked[:limit], MORE if len(ranked) > limit else None


def _tag_weights(db: Session, tag_ids: list[int]) -> dict[int, float]:
    """How much sharing each tag counts: rare tags more than common ones (inverse
    document frequency over ready videos)."""
    if not tag_ids:
        return {}
    total = db.scalar(select(func.count(Video.id)).where(Video.status == VIDEO_READY)) or 1
    counts = dict(
        db.execute(
            select(video_tags.c.tag_id, func.count())
            .where(video_tags.c.tag_id.in_(tag_ids))
            .group_by(video_tags.c.tag_id)
        ).all()
    )
    return {t: math.log(1 + total / max(counts.get(t, 1), 1)) for t in tag_ids}


def _following_query(
    db: Session, user: User, rule: visibility.Rule, settings: Settings
) -> Select[tuple[Video]]:
    since = utcnow() - timedelta(days=ranking.FOLLOW.fresh_days)
    watched = verdicts.watched_video_ids(user.id, settings)
    return visible_videos(rule).where(
        Video.creator_id.in_(select(Follow.creator_id).where(Follow.user_id == user.id)),
        func.coalesce(Video.published_at, Video.imported_at) >= since,
        Video.id.not_in(watched),
        reposts.unseen_clause(watched),
    )


def following_feed(
    db: Session,
    user: User,
    rule: visibility.Rule,
    settings: Settings,
    exclude: set[int],
    limit: int = PAGE_SIZE,
) -> tuple[list[Video], str | None]:
    """New from people you follow: their unwatched videos from the last
    FOLLOW.fresh_days, newest first. Paged by exclusion."""
    limit = max(1, min(limit, MAX_PAGE_SIZE))
    query = _following_query(db, user, rule, settings)
    if exclude:
        query = query.where(Video.id.not_in(exclude), reposts.unseen_clause(exclude))
    newest = func.coalesce(Video.published_at, Video.imported_at).desc()
    rows = reposts.once(db.scalars(query.order_by(newest, Video.id.desc()).limit(limit * 2 + 2)))
    return rows[:limit], MORE if len(rows) > limit else None


def following_count(db: Session, user: User, settings: Settings) -> int:
    """How many new videos from people you follow there are (a repost counts once),
    at most FOLLOWING_COUNT_MAX."""
    rule = visibility.rule_for(db, user)
    query = (
        _following_query(db, user, rule, settings)
        .with_only_columns(func.coalesce(Video.repost_group, -Video.id))
        .distinct()
        .limit(FOLLOWING_COUNT_MAX + 1)
    )
    return min(
        db.scalar(select(func.count()).select_from(query.subquery())) or 0,
        FOLLOWING_COUNT_MAX,
    )


def creator_video_count(db: Session, user: User | None, creator_id: int) -> int:
    """How many of a creator's videos this viewer can see (the info sheet shows it)."""
    query = visible_videos(visibility.rule_for(db, user)).where(Video.creator_id == creator_id)
    return db.scalar(select(func.count()).select_from(query.subquery())) or 0


def viewable_video(db: Session, user: User | None, video_id: int) -> Video | None:
    """The video if this viewer may open it (page, file or thumbnail), else None.

    Super admins can open any video (the media library needs that). Everyone else needs
    a ready video from a source their visibility rule allows.
    """
    video = db.get(Video, video_id)
    if video is None:
        return None
    if user is not None and user.is_admin:
        # Admins open hidden ones too; limited admins only on their own sources.
        if user.is_super_admin or visibility.rule_for(db, user).allows(video.source_id):
            return video
        return None
    if video.status != VIDEO_READY:
        return None
    if not visibility.rule_for(db, user).allows(video.source_id):
        return None
    return video


def view_for_filter(
    db: Session,
    user: User | None,
    flt: FeedFilter | None,
    sort: str | None = None,
    new_only: bool | None = None,
    seed: int = 0,
) -> FeedView | None:
    """The view for a collection or mood feed (its stored settings, with any request
    overrides), or a search (only new unless it says all). None for other feeds. Raises
    FeedNotFoundError if it isn't yours."""
    if flt is not None and flt.kind == SEARCH:
        return resolve_view(SEARCH, None, not flt.everything, sort, new_only, seed)
    if flt is not None and flt.kind in SORTABLE_KINDS:
        if not sort:
            return None
        return resolve_view(flt.kind, None, False, sort, False, seed)
    if flt is None or flt.kind not in VIEW_KINDS:
        return None
    if user is None:
        raise FeedNotFoundError
    entity: Collection | Mood | None = db.get(
        Collection if flt.kind == "collection" else Mood, flt.id
    )
    if entity is None or entity.user_id != user.id:
        raise FeedNotFoundError
    return resolve_view(flt.kind, entity.feed_sort, entity.new_only, sort, new_only, seed)
