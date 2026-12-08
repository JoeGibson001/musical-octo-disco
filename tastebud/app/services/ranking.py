"""Popularity from the source site's metrics, and the feed's rank (CLAUDE.md section 6).

Popularity is 0 to 1 *within each source*, because view counts on different sites
aren't comparable:

  raw = views_weight * log(1 + views)
      + velocity_weight * log(1 + views per day since publish, with a floor on age)
      + engagement_weight * engagement bonus (likes and comments relative to views)

Each source's raw values are turned into percentiles, so the most popular video
on a source is 1 and the least is 0. Videos without metrics get the source's
median. Age changes every day, so popularity is recomputed regularly, and for a
source whenever its videos or metrics change.

The feed's rank leans slightly towards the viewer's taste:

  rank = (1 - w) * popularity + w * preference      (w = PREFERENCE_WEIGHT)

Creators the viewer follows get a lift: their preference goes up by
FOLLOW.preference_bonus (at most 1), and their new videos get up to
FOLLOW.fresh_boost added to the rank, fading to nothing over FOLLOW.fresh_days.
"""

from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from statistics import median

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.db import utcnow
from app.models import Recipe, Video

NEUTRAL_POPULARITY = 0.5


@dataclass(frozen=True)
class PopularityWeights:
    views: float = 0.45
    velocity: float = 0.45
    engagement: float = 0.10
    # A video younger than this counts as this old, so a few lucky hours
    # don't give a brand new video an enormous views-per-day figure.
    age_floor_days: float = 2.0
    # Engagement ((likes + 2 * comments) / views) at or above this is the full bonus.
    engagement_full: float = 0.10


WEIGHTS = PopularityWeights()

# Log scales: these keep the three parts roughly comparable in size.
_VIEWS_SCALE = math.log1p(10_000_000)
_VELOCITY_SCALE = math.log1p(1_000_000)


def raw_popularity(
    views: int | None,
    likes: int | None,
    comments: int | None,
    published_at: datetime | None,
    imported_at: datetime | None,
    now: datetime,
    weights: PopularityWeights = WEIGHTS,
) -> float | None:
    """A comparable number for videos on the same source. None without a view count."""
    if views is None:
        return None
    views = max(views, 0)
    born = published_at or imported_at or now
    age_days = max((now - born).total_seconds() / 86400, weights.age_floor_days)
    per_day = views / age_days
    engagement = 0.0
    if views > 0:
        ratio = ((likes or 0) + 2 * (comments or 0)) / views
        engagement = min(ratio / weights.engagement_full, 1.0)
    return (
        weights.views * math.log1p(views) / _VIEWS_SCALE
        + weights.velocity * math.log1p(per_day) / _VELOCITY_SCALE
        + weights.engagement * engagement
    )


def percentiles(values: dict[int, float]) -> dict[int, float]:
    """Each key's value as a 0..1 percentile (ties share their average position)."""
    if not values:
        return {}
    if len(values) == 1:
        return {key: 1.0 for key in values}
    ordered = sorted(values.items(), key=lambda kv: kv[1])
    result: dict[int, float] = {}
    i = 0
    last = len(ordered) - 1
    while i < len(ordered):
        j = i
        while j + 1 < len(ordered) and ordered[j + 1][1] == ordered[i][1]:
            j += 1
        position = (i + j) / 2 / last
        for k in range(i, j + 1):
            result[ordered[k][0]] = position
        i = j + 1
    return result


def recompute_popularity(
    db: Session, source_ids: Iterable[int] | None = None, now: datetime | None = None
) -> int:
    """Recompute video.popularity for the given sources (all if None). Returns rows changed."""
    now = now or utcnow()
    query = select(
        Video.id,
        Video.source_id,
        Video.view_count,
        Video.like_count,
        Video.comment_count,
        Video.published_at,
        Video.imported_at,
        Video.popularity,
    )
    if source_ids is not None:
        ids = list(source_ids)
        if not ids:
            return 0
        query = query.where(Video.source_id.in_(ids))

    by_source: dict[int, list[tuple[int, float | None, float | None]]] = defaultdict(list)
    for row in db.execute(query):
        raw = raw_popularity(
            row.view_count,
            row.like_count,
            row.comment_count,
            row.published_at,
            row.imported_at,
            now,
        )
        by_source[row.source_id].append((row.id, raw, row.popularity))

    changed: list[dict[str, float | int]] = []
    for rows in by_source.values():
        known = {vid: raw for vid, raw, _ in rows if raw is not None}
        scaled = percentiles(known)
        fallback = median(scaled.values()) if scaled else NEUTRAL_POPULARITY
        for vid, _, old in rows:
            new = round(scaled.get(vid, fallback), 6)
            if old is None or abs(old - new) > 1e-9:
                changed.append({"id": vid, "popularity": new})
    if changed:
        db.execute(update(Video), changed)
        db.commit()
    return len(changed)


def rank(popularity: float | None, preference: float, weight: float) -> float:
    pop = NEUTRAL_POPULARITY if popularity is None else popularity
    return (1 - weight) * pop + weight * preference


@dataclass(frozen=True)
class FollowWeights:
    preference_bonus: float = 0.3
    fresh_boost: float = 0.4
    fresh_days: float = 14.0


FOLLOW = FollowWeights()


def followed_rank(
    popularity: float | None,
    preference: float,
    weight: float,
    published: datetime | None,
    now: datetime,
    weights: FollowWeights = FOLLOW,
) -> float:
    """rank() for a creator the viewer follows: a preference lift, plus a boost for new
    videos (published, or imported when the site gave no date) that fades with age."""
    base = rank(popularity, min(1.0, preference + weights.preference_bonus), weight)
    if published is None:
        return base
    age_days = max(0.0, (now - published).total_seconds() / 86400)
    return base + weights.fresh_boost * max(0.0, 1 - age_days / weights.fresh_days)


# --- recipes (CLAUDE.md section 17) --------------------------------------------------


@dataclass(frozen=True)
class RecipePopularityWeights:
    ratings: float = 0.6
    comments: float = 0.4
    # A recipe younger than this counts as this old for comments per day.
    age_floor_days: float = 7.0
    # Stars for a recipe nobody has rated yet.
    unrated_stars: float = 4.0


RECIPE_WEIGHTS = RecipePopularityWeights()
_RATINGS_SCALE = math.log1p(10_000)
_COMMENTS_PER_DAY_SCALE = math.log1p(100)


def raw_recipe_popularity(
    rating_value: float | None,
    rating_count: int | None,
    comment_count: int | None,
    published_at: datetime | None,
    imported_at: datetime | None,
    now: datetime,
    weights: RecipePopularityWeights = RECIPE_WEIGHTS,
) -> float | None:
    """(log rating count + log comments per day) times the star rating. None without either
    count."""
    if rating_count is None and comment_count is None:
        return None
    born = published_at or imported_at or now
    age_days = max((now - born).total_seconds() / 86400, weights.age_floor_days)
    per_day = max(comment_count or 0, 0) / age_days
    stars = rating_value if rating_value and (rating_count or 0) > 0 else weights.unrated_stars
    stars = min(max(stars, 0.0), 5.0)
    base = (
        weights.ratings * math.log1p(max(rating_count or 0, 0)) / _RATINGS_SCALE
        + weights.comments * math.log1p(per_day) / _COMMENTS_PER_DAY_SCALE
    )
    return base * stars / 5


def recompute_recipe_popularity(
    db: Session, source_ids: Iterable[int] | None = None, now: datetime | None = None
) -> int:
    """Recompute recipe.popularity per source, like videos. Returns rows changed."""
    now = now or utcnow()
    query = select(
        Recipe.id,
        Recipe.source_id,
        Recipe.rating_value,
        Recipe.rating_count,
        Recipe.comment_count,
        Recipe.published_at,
        Recipe.imported_at,
        Recipe.popularity,
    )
    if source_ids is not None:
        ids = list(source_ids)
        if not ids:
            return 0
        query = query.where(Recipe.source_id.in_(ids))
    by_source: dict[int, list[tuple[int, float | None, float | None]]] = defaultdict(list)
    for row in db.execute(query):
        raw = raw_recipe_popularity(
            row.rating_value,
            row.rating_count,
            row.comment_count,
            row.published_at,
            row.imported_at,
            now,
        )
        by_source[row.source_id].append((row.id, raw, row.popularity))
    changed: list[dict[str, float | int]] = []
    for rows in by_source.values():
        known = {rid: raw for rid, raw, _ in rows if raw is not None}
        scaled = percentiles(known)
        fallback = median(scaled.values()) if scaled else NEUTRAL_POPULARITY
        for rid, _, old in rows:
            new = round(scaled.get(rid, fallback), 6)
            if old is None or abs(old - new) > 1e-9:
                changed.append({"id": rid, "popularity": new})
    if changed:
        db.execute(update(Recipe), changed)
        db.commit()
    return len(changed)
