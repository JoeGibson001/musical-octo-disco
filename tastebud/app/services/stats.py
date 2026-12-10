"""Your stats (CLAUDE.md section 21): what you watched, liked and saved in a week, month,
year or all time, compared with the same stretch of the period before, a trend over the
period, your habits, and your top creators, tags, moods, obsessions and likes.

Periods are Sydney time (weeks start on Monday); the DB holds UTC. Counts are your own
activity, so they're all yours to see, but names follow visibility like everywhere else:
a creator or tag you can't see is left out of the lists, and only videos and recipes you
can see are shown.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db import utcnow
from app.models import (
    COLLECTION_CUSTOM,
    COLLECTION_FAVOURITES,
    COLLECTION_LIKED,
    DISLIKE,
    LIKE,
    Collection,
    CollectionItem,
    Creator,
    Follow,
    Mood,
    ObsessionCount,
    ObsessionStart,
    Recipe,
    RecipeCollectionItem,
    RecipeVerdict,
    Tag,
    User,
    Verdict,
    Video,
    View,
    recipe_tags,
    video_tags,
)
from app.services import links, moods, taste, visibility
from app.services.experiments import TIME_ZONE

PERIODS = ("week", "month", "year", "all")
MAX_OFFSET = 520
TOP = 10
TOP_ITEMS = 12
# All time: a bar a month up to this many months, else a bar a year.
MAX_MONTH_BARS = 24
DAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
DAY_NAMES = ("Mondays", "Tuesdays", "Wednesdays", "Thursdays", "Fridays", "Saturdays", "Sundays")
MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
MONTH_NAMES = (
    "January",
    "February",
    "March",
    "April",
    "May",
    "June",
    "July",
    "August",
    "September",
    "October",
    "November",
    "December",
)


class StatsError(ValueError):
    pass


@dataclass(frozen=True)
class Bucket:
    label: str
    start: datetime
    end: datetime


@dataclass(frozen=True)
class Span:
    """A period in Sydney time: [start, end), split into buckets for the trend."""

    kind: str
    offset: int
    start: datetime
    end: datetime
    label: str
    buckets: list[Bucket]
    # What the comparison is with ("last week"), None for all time.
    previous_label: str | None = None


def _midnight(day: date) -> datetime:
    return datetime.combine(day, time(), tzinfo=TIME_ZONE)


def _add_months(year: int, month: int, n: int) -> tuple[int, int]:
    index = year * 12 + (month - 1) + n
    return index // 12, index % 12 + 1


def _day_label(day: date) -> str:
    return f"{day.day} {MONTHS[day.month - 1]} {day.year}"


def span_for(kind: str, offset: int, now: datetime, first: datetime | None = None) -> Span:
    """The week, month or year `offset` periods back from the one `now` is in, or all
    time (from the month of `first`, the earliest activity)."""
    if kind not in PERIODS:
        raise StatsError(f"Unknown period {kind!r}.")
    if not 0 <= offset <= MAX_OFFSET:
        raise StatsError("That's too far back.")
    today = now.astimezone(TIME_ZONE).date()
    if kind == "week":
        monday = today - timedelta(days=today.weekday(), weeks=offset)
        days = [monday + timedelta(days=i) for i in range(7)]
        label = (
            "This week"
            if offset == 0
            else "Last week"
            if offset == 1
            else f"{_day_label(monday)} to {_day_label(days[-1])}"
        )
        buckets = [
            Bucket(DAYS[i], _midnight(d), _midnight(d + timedelta(days=1)))
            for i, d in enumerate(days)
        ]
        previous = "last week" if offset == 0 else "the week before"
        return Span(kind, offset, buckets[0].start, buckets[-1].end, label, buckets, previous)
    if kind == "month":
        year, month = _add_months(today.year, today.month, -offset)
        first_day = date(year, month, 1)
        next_year, next_month = _add_months(year, month, 1)
        last_day = date(next_year, next_month, 1) - timedelta(days=1)
        buckets = [
            Bucket(
                str(d),
                _midnight(date(year, month, d)),
                _midnight(date(year, month, d) + timedelta(days=1)),
            )
            for d in range(1, last_day.day + 1)
        ]
        label = f"{MONTH_NAMES[month - 1]} {year}"
        previous = "last month" if offset == 0 else "the month before"
        return Span(kind, offset, _midnight(first_day), buckets[-1].end, label, buckets, previous)
    if kind == "year":
        year = today.year - offset
        buckets = []
        for m in range(1, 13):
            ny, nm = _add_months(year, m, 1)
            buckets.append(
                Bucket(MONTHS[m - 1], _midnight(date(year, m, 1)), _midnight(date(ny, nm, 1)))
            )
        previous = "last year" if offset == 0 else "the year before"
        return Span(kind, offset, buckets[0].start, buckets[-1].end, str(year), buckets, previous)
    # All time: from the month of the first activity to this month.
    start_day = (first or now).astimezone(TIME_ZONE).date().replace(day=1)
    months = (today.year - start_day.year) * 12 + today.month - start_day.month + 1
    buckets = []
    if months <= MAX_MONTH_BARS:
        for i in range(months):
            y, m = _add_months(start_day.year, start_day.month, i)
            ny, nm = _add_months(y, m, 1)
            label = MONTHS[m - 1] if m != 1 and i else f"{MONTHS[m - 1]} {y}"
            buckets.append(Bucket(label, _midnight(date(y, m, 1)), _midnight(date(ny, nm, 1))))
    else:
        for y in range(start_day.year, today.year + 1):
            buckets.append(Bucket(str(y), _midnight(date(y, 1, 1)), _midnight(date(y + 1, 1, 1))))
    return Span(kind, 0, buckets[0].start, buckets[-1].end, "All time", buckets, None)


@dataclass
class Activity:
    """What a user did between two times."""

    video_verdicts: list[tuple[str, datetime, int, int | None]] = field(default_factory=list)
    recipe_verdicts: list[tuple[str, datetime, int, int | None]] = field(default_factory=list)
    # (first seen, seconds watched, video id, creator id)
    views: list[tuple[datetime, float, int, int | None]] = field(default_factory=list)
    favourites: int = 0
    saved: int = 0
    follows: int = 0
    obsessions: list[tuple[int, datetime]] = field(default_factory=list)
    matches: int = 0

    def times(self) -> list[datetime]:
        return [
            *(t for _, t, _, _ in self.video_verdicts),
            *(t for _, t, _, _ in self.recipe_verdicts),
            *(t for t, _, _, _ in self.views),
        ]


def _collect(db: Session, user: User, videos: bool, start: datetime, end: datetime) -> Activity:
    act = Activity()
    if videos:
        act.video_verdicts = [
            (value, at, video_id, creator_id)
            for value, at, video_id, creator_id in db.execute(
                select(Verdict.value, Verdict.updated_at, Verdict.video_id, Video.creator_id)
                .join(Video, Video.id == Verdict.video_id)
                .where(
                    Verdict.user_id == user.id,
                    Verdict.updated_at >= start,
                    Verdict.updated_at < end,
                )
            )
        ]
        seen_at = func.coalesce(View.first_viewed_at, View.last_viewed_at)
        act.views = [
            (at, watched or 0.0, video_id, creator_id)
            for at, watched, video_id, creator_id in db.execute(
                select(seen_at, View.watched_s, View.video_id, Video.creator_id)
                .join(Video, Video.id == View.video_id)
                .where(View.user_id == user.id, seen_at >= start, seen_at < end)
            )
        ]
    act.recipe_verdicts = [
        (value, at, recipe_id, creator_id)
        for value, at, recipe_id, creator_id in db.execute(
            select(
                RecipeVerdict.value,
                RecipeVerdict.updated_at,
                RecipeVerdict.recipe_id,
                Recipe.creator_id,
            )
            .join(Recipe, Recipe.id == RecipeVerdict.recipe_id)
            .where(
                RecipeVerdict.user_id == user.id,
                RecipeVerdict.updated_at >= start,
                RecipeVerdict.updated_at < end,
            )
        )
    ]

    def added(kind: str, custom: bool = False) -> int:
        kinds = Collection.kind == kind
        total = 0
        if videos:
            total += (
                db.scalar(
                    select(func.count())
                    .select_from(CollectionItem)
                    .join(Collection, Collection.id == CollectionItem.collection_id)
                    .where(
                        Collection.user_id == user.id,
                        kinds,
                        CollectionItem.added_at >= start,
                        CollectionItem.added_at < end,
                    )
                )
                or 0
            )
        total += (
            db.scalar(
                select(func.count())
                .select_from(RecipeCollectionItem)
                .join(Collection, Collection.id == RecipeCollectionItem.collection_id)
                .where(
                    Collection.user_id == user.id,
                    kinds,
                    RecipeCollectionItem.added_at >= start,
                    RecipeCollectionItem.added_at < end,
                )
            )
            or 0
        )
        return total

    act.favourites = added(COLLECTION_FAVOURITES)
    act.saved = added(COLLECTION_CUSTOM)
    act.follows = (
        db.scalar(
            select(func.count()).where(
                Follow.user_id == user.id, Follow.created_at >= start, Follow.created_at < end
            )
        )
        or 0
    )
    act.obsessions = list(
        db.execute(
            select(ObsessionStart.creator_id, ObsessionStart.started_at).where(
                ObsessionStart.user_id == user.id,
                ObsessionStart.started_at >= start,
                ObsessionStart.started_at < end,
            )
        )
        .tuples()
        .all()
    )
    partners = links.partner_ids(db, user.id)
    liked = [rid for value, _, rid, _ in act.recipe_verdicts if value == LIKE]
    if partners and liked:
        act.matches = (
            db.scalar(
                select(func.count(func.distinct(RecipeVerdict.recipe_id))).where(
                    RecipeVerdict.recipe_id.in_(liked),
                    RecipeVerdict.user_id.in_(partners),
                    RecipeVerdict.value == LIKE,
                )
            )
            or 0
        )
    return act


def _totals(act: Activity) -> dict[str, Any]:
    video_likes = sum(1 for v, *_ in act.video_verdicts if v == LIKE)
    video_dislikes = sum(1 for v, *_ in act.video_verdicts if v == DISLIKE)
    recipe_likes = sum(1 for v, *_ in act.recipe_verdicts if v == LIKE)
    recipe_dislikes = sum(1 for v, *_ in act.recipe_verdicts if v == DISLIKE)
    likes = video_likes + recipe_likes
    dislikes = video_dislikes + recipe_dislikes
    days = {t.astimezone(TIME_ZONE).date() for t in act.times()}
    return {
        "seen": len(act.views),
        "watch_seconds": round(sum(w for _, w, _, _ in act.views)),
        "likes": likes,
        "dislikes": dislikes,
        "video_likes": video_likes,
        "video_dislikes": video_dislikes,
        "recipe_likes": recipe_likes,
        "recipe_dislikes": recipe_dislikes,
        "recipes_judged": recipe_likes + recipe_dislikes,
        "like_rate": round(likes / (likes + dislikes), 3) if likes + dislikes else None,
        "favourites": act.favourites,
        "saved": act.saved,
        "follows": act.follows,
        "obsessions": len(act.obsessions),
        "matches": act.matches,
        "active_days": len(days),
    }


def _first_activity(db: Session, user: User) -> datetime | None:
    candidates = [
        db.scalar(select(func.min(View.first_viewed_at)).where(View.user_id == user.id)),
        db.scalar(select(func.min(View.last_viewed_at)).where(View.user_id == user.id)),
        db.scalar(select(func.min(Verdict.created_at)).where(Verdict.user_id == user.id)),
        db.scalar(
            select(func.min(RecipeVerdict.created_at)).where(RecipeVerdict.user_id == user.id)
        ),
    ]
    found = [c for c in candidates if c is not None]
    return min(found) if found else None


def _active_dates(db: Session, user: User) -> set[date]:
    """Every Sydney day this user watched or judged something."""
    stamps: list[datetime] = []
    for column, owner in (
        (View.last_viewed_at, View.user_id),
        (View.first_viewed_at, View.user_id),
        (Verdict.updated_at, Verdict.user_id),
        (Verdict.created_at, Verdict.user_id),
        (RecipeVerdict.updated_at, RecipeVerdict.user_id),
        (RecipeVerdict.created_at, RecipeVerdict.user_id),
    ):
        stamps += [t for t in db.scalars(select(column).where(owner == user.id)) if t]
    return {t.astimezone(TIME_ZONE).date() for t in stamps}


def streaks(days: set[date], today: date) -> tuple[int, int]:
    """(current, longest): days in a row with something watched or judged. The current
    one still counts if today is still to come (it ran to yesterday)."""
    longest = run = 0
    previous: date | None = None
    for day in sorted(days):
        run = run + 1 if previous is not None and day - previous == timedelta(days=1) else 1
        longest = max(longest, run)
        previous = day
    current = 0
    day = today if today in days else today - timedelta(days=1)
    while day in days:
        current += 1
        day -= timedelta(days=1)
    return current, longest


def _hour_label(hour: int) -> str:
    suffix = "am" if hour < 12 else "pm"
    return f"{hour % 12 or 12} {suffix}"


def _creator_out(creator: Creator) -> dict[str, Any]:
    return {
        "id": creator.id,
        "name": creator.name,
        "handle": creator.handle,
        "avatar_url": f"/media/avatars/{creator.id}",
    }


def build(
    db: Session, user: User, kind: str, offset: int = 0, now: datetime | None = None
) -> dict[str, Any]:
    """Everything the Stats screen shows for one period."""
    now = now or utcnow()
    rule = visibility.rule_for(db, user)
    videos = rule.videos
    first = _first_activity(db, user)
    span = span_for(kind, offset, now, first)
    start, end = span.start.astimezone(UTC), span.end.astimezone(UTC)
    act = _collect(db, user, videos, start, end)
    totals = _totals(act)

    # The same stretch of the period before (all of it, unless this one is still going).
    previous = None
    if kind != "all":
        before = span_for(kind, offset + 1, now)
        elapsed = min(end, now) - start
        prev_end = min(before.end.astimezone(UTC), before.start.astimezone(UTC) + elapsed)
        previous = _totals(_collect(db, user, videos, before.start.astimezone(UTC), prev_end))

    # The trend: what happened in each day or month of the period.
    trend = []
    for bucket in span.buckets:
        b_start, b_end = bucket.start.astimezone(UTC), bucket.end.astimezone(UTC)

        def inside(t: datetime, b_start: datetime = b_start, b_end: datetime = b_end) -> bool:
            return b_start <= t < b_end

        trend.append(
            {
                "label": bucket.label,
                "seen": sum(1 for t, *_ in act.views if inside(t)),
                "likes": sum(1 for v, t, *_ in act.video_verdicts if v == LIKE and inside(t))
                + sum(1 for v, t, *_ in act.recipe_verdicts if v == LIKE and inside(t)),
                "dislikes": sum(1 for v, t, *_ in act.video_verdicts if v == DISLIKE and inside(t))
                + sum(1 for v, t, *_ in act.recipe_verdicts if v == DISLIKE and inside(t)),
                "recipes": sum(1 for _, t, *_ in act.recipe_verdicts if inside(t)),
                "future": b_start > now,
            }
        )

    # Habits: the busiest day of the week and hour of the day, and streaks.
    local = [t.astimezone(TIME_ZONE) for t in act.times()]
    weekday = Counter(t.weekday() for t in local).most_common(1)
    hour = Counter(t.hour for t in local).most_common(1)
    current, longest = streaks(_active_dates(db, user), now.astimezone(TIME_ZONE).date())
    habits = {
        "busiest_day": DAY_NAMES[weekday[0][0]] if weekday else None,
        "busiest_hour": _hour_label(hour[0][0]) if hour else None,
        "streak": current,
        "longest_streak": longest,
    }

    # Top creators: by likes, then by how many of their videos you saw.
    video_likes = Counter(c for v, _, _, c in act.video_verdicts if v == LIKE and c)
    recipe_likes = Counter(c for v, _, _, c in act.recipe_verdicts if v == LIKE and c)
    seen = Counter(c for _, _, _, c in act.views if c)
    ids = set(video_likes) | set(recipe_likes) | set(seen)
    shown = taste.visible_ids(db, rule, taste.ENTITY_CREATOR, ids)
    ranked = sorted(shown, key=lambda c: (-(video_likes[c] + recipe_likes[c]), -seen[c], c))[:TOP]
    by_id = {c.id: c for c in db.scalars(select(Creator).where(Creator.id.in_(ranked)))}
    creators = [
        {
            **_creator_out(by_id[c]),
            "likes": video_likes[c] + recipe_likes[c],
            "video_likes": video_likes[c],
            "recipe_likes": recipe_likes[c],
            "seen": seen[c],
        }
        for c in ranked
        if c in by_id
    ]

    # Top tags: every tag on a video or recipe you liked.
    liked_videos = [vid for v, _, vid, _ in act.video_verdicts if v == LIKE]
    liked_recipes = [rid for v, _, rid, _ in act.recipe_verdicts if v == LIKE]
    tag_video = Counter(
        db.scalars(select(video_tags.c.tag_id).where(video_tags.c.video_id.in_(liked_videos)))
        if liked_videos
        else []
    )
    tag_recipe = Counter(
        db.scalars(select(recipe_tags.c.tag_id).where(recipe_tags.c.recipe_id.in_(liked_recipes)))
        if liked_recipes
        else []
    )
    tag_ids = taste.visible_ids(db, rule, taste.ENTITY_TAG, set(tag_video) | set(tag_recipe))
    top_tags = sorted(tag_ids, key=lambda t: (-(tag_video[t] + tag_recipe[t]), t))[:TOP]
    names = dict(db.execute(select(Tag.id, Tag.name).where(Tag.id.in_(top_tags))).tuples().all())
    tags = [
        {
            "id": t,
            "name": names[t],
            "likes": tag_video[t] + tag_recipe[t],
            "video_likes": tag_video[t],
            "recipe_likes": tag_recipe[t],
        }
        for t in top_tags
        if t in names
    ]

    # Moods: how many of your likes fall in each of your moods.
    mood_rows = []
    for mood in db.scalars(select(Mood).where(Mood.user_id == user.id)):
        n_videos = (
            db.scalar(select(func.count()).where(Video.id.in_(liked_videos), moods.clause(mood)))
            if liked_videos
            else 0
        ) or 0
        n_recipes = (
            db.scalar(
                select(func.count()).where(Recipe.id.in_(liked_recipes), moods.clause(mood, Recipe))
            )
            if liked_recipes
            else 0
        ) or 0
        if n_videos + n_recipes:
            mood_rows.append(
                {
                    "id": mood.id,
                    "name": mood.name,
                    "icon": mood.icon,
                    "likes": n_videos + n_recipes,
                    "video_likes": n_videos,
                    "recipe_likes": n_recipes,
                }
            )
    mood_rows.sort(key=lambda m: (-m["likes"], m["name"].lower()))

    # Obsessions: who you picked most (all time: every pick, from before the log too).
    if kind == "all":
        picked = Counter(
            dict(
                db.execute(
                    select(ObsessionCount.creator_id, ObsessionCount.times).where(
                        ObsessionCount.user_id == user.id, ObsessionCount.times > 0
                    )
                )
                .tuples()
                .all()
            )
        )
        totals["obsessions"] = sum(picked.values())
    else:
        picked = Counter(c for c, _ in act.obsessions)
    obsessed = sorted(
        taste.visible_ids(db, rule, taste.ENTITY_CREATOR, picked), key=lambda c: (-picked[c], c)
    )[:TOP]
    by_id = {c.id: c for c in db.scalars(select(Creator).where(Creator.id.in_(obsessed)))}
    obsessions = [{**_creator_out(by_id[c]), "times": picked[c]} for c in obsessed if c in by_id]

    # What you liked: the most popular of them you can still see.
    from app.services.feed import visible_videos  # feed imports a lot
    from app.services.recipes import visible_recipes

    liked_items: list[dict[str, Any]] = []
    if liked_videos:
        for video in db.scalars(
            visible_videos(rule)
            .where(Video.id.in_(liked_videos))
            .order_by(Video.popularity.desc().nulls_last(), Video.id.desc())
            .limit(TOP_ITEMS)
        ):
            liked_items.append(
                {
                    "kind": "video",
                    "id": video.id,
                    "title": video.title,
                    "thumb_url": f"/media/thumbs/{video.id}" if video.thumb_path else None,
                    "creator_id": video.creator_id,
                }
            )
    if liked_recipes:
        for recipe in db.scalars(
            visible_recipes(rule)
            .where(Recipe.id.in_(liked_recipes))
            .order_by(Recipe.popularity.desc().nulls_last(), Recipe.id.desc())
            .limit(TOP_ITEMS)
        ):
            liked_items.append(
                {
                    "kind": "recipe",
                    "id": recipe.id,
                    "title": recipe.title,
                    "thumb_url": f"/media/recipe-thumbs/{recipe.id}" if recipe.thumb_path else None,
                    "creator_id": recipe.creator_id,
                }
            )

    collections = dict(
        db.execute(
            select(Collection.kind, Collection.id).where(
                Collection.user_id == user.id,
                Collection.kind.in_((COLLECTION_LIKED, COLLECTION_FAVOURITES)),
            )
        )
        .tuples()
        .all()
    )
    return {
        "period": kind,
        "offset": span.offset,
        "label": span.label,
        "start": span.start.date(),
        "end": (span.end - timedelta(days=1)).date(),
        "has_earlier": kind != "all" and first is not None and first < start,
        "has_later": kind != "all" and span.offset > 0,
        "previous_label": span.previous_label,
        "videos": videos,
        "totals": totals,
        "previous": previous,
        "trend": trend,
        "habits": habits,
        "creators": creators,
        "tags": tags,
        "moods": mood_rows,
        "obsessions": obsessions,
        "liked": liked_items,
        "liked_collection_id": collections.get(COLLECTION_LIKED),
        "favourites_collection_id": collections.get(COLLECTION_FAVOURITES),
    }
