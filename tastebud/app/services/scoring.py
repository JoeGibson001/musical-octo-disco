"""Taste scores (CLAUDE.md sections 5 and 17). All the formulas live here so they're easy
to tune.

Videos:
- A like adds to the video's creator and every one of its tags.
- A dislike counts against the creator only. Tags are never marked down.

Recipes (they share creators and tags with videos, so taste carries across):
- A like adds to the recipe's author and every one of its tags.
- A dislike counts against the author and, lightly (tag_dislike), against the
  recipe's course and cuisine tags. Ingredients and site categories are never
  marked down.

Changing or removing a verdict reverses the old effect first.

Creator score: smoothed like ratio (likes + 1) / (likes + dislikes + 2), so an
unseen creator is 0.5. Tag score: a saturating count of likes, less a light
weight for recipe dislikes, 1 - 1 / (1 + net / k): 0 is neutral, it climbs
towards 1, and a tag with more weighted dislikes than likes goes below 0.

A video's or recipe's preference blends its creator's score with its best few
tag scores, less a penalty for its worst tag if that is below 0.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass

from sqlalchemy import case, delete, func, literal, select
from sqlalchemy.orm import Session

from app.models import (
    DISLIKE,
    ENTITY_CREATOR,
    ENTITY_TAG,
    LIKE,
    TAG_COURSE,
    TAG_CUISINE,
    Recipe,
    RecipeVerdict,
    Score,
    Verdict,
    Video,
    recipe_tags,
)
from app.models.media import video_tags

# Recipe tags a dislike counts (lightly) against.
DISLIKED_RECIPE_TAG_KINDS = (TAG_COURSE, TAG_CUISINE)


@dataclass(frozen=True)
class ScoringWeights:
    tag_k: float = 3.0  # likes for a tag to reach 0.5
    creator: float = 0.6  # share of the preference from the creator
    tags: float = 0.4  # share from the tags
    top_tags: int = 3  # how many of the best tags count
    # A recipe dislike counts this much against its course and cuisine tags
    # (RECIPE_DISLIKE_WEIGHT): two dislikes cancel one like.
    tag_dislike: float = 0.5


WEIGHTS = ScoringWeights()
NEUTRAL_CREATOR = 0.5
NEUTRAL_TAG = 0.0


def creator_score(likes: int, dislikes: int) -> float:
    return (likes + 1) / (likes + dislikes + 2)


def tag_score(likes: int, dislikes: int = 0, weights: ScoringWeights = WEIGHTS) -> float:
    """-1..1. Likes climb towards 1; recipe dislikes (weighted) pull towards -1."""
    net = likes - weights.tag_dislike * dislikes
    saturated = 1 - 1 / (1 + abs(net) / weights.tag_k)
    return saturated if net >= 0 else -saturated


def preference(
    creator: float | None, tags: Iterable[float], weights: ScoringWeights = WEIGHTS
) -> float:
    """0..1. Unknown creators count as neutral (0.5); unknown tags as 0."""
    values = list(tags)
    best = sorted(values, reverse=True)[: weights.top_tags]
    tag_part = sum(v for v in best if v > 0) / weights.top_tags if best else 0.0
    penalty = min(0.0, min(values)) if values else 0.0
    creator_part = NEUTRAL_CREATOR if creator is None else creator
    value = weights.creator * creator_part + weights.tags * (tag_part + penalty)
    return min(1.0, max(0.0, value))


def _rescore(row: Score) -> None:
    if row.entity_type == ENTITY_CREATOR:
        row.score = creator_score(row.likes, row.dislikes)
    else:
        row.score = tag_score(row.likes, row.dislikes)


def _bump(db: Session, user_id: int, entity_type: str, entity_id: int, likes: int, dislikes: int):
    row = db.get(Score, (user_id, entity_type, entity_id))
    if row is None:
        row = Score(
            user_id=user_id, entity_type=entity_type, entity_id=entity_id, likes=0, dislikes=0
        )
        db.add(row)
    row.likes = max(0, (row.likes or 0) + likes)
    row.dislikes = max(0, (row.dislikes or 0) + dislikes)
    _rescore(row)


def _apply(db: Session, user_id: int, video: Video, value: str, sign: int) -> None:
    if value == LIKE:
        if video.creator_id is not None:
            _bump(db, user_id, ENTITY_CREATOR, video.creator_id, sign, 0)
        for tag in video.tags:
            _bump(db, user_id, ENTITY_TAG, tag.id, sign, 0)
    elif value == DISLIKE and video.creator_id is not None:
        _bump(db, user_id, ENTITY_CREATOR, video.creator_id, 0, sign)


def change_verdict(
    db: Session, user_id: int, video: Video, old: str | None, new: str | None
) -> None:
    """Update scores for a verdict going from old to new (either may be None). No commit."""
    if old == new:
        return
    if old is not None:
        _apply(db, user_id, video, old, -1)
    if new is not None:
        _apply(db, user_id, video, new, +1)
    db.flush()


def recipe_tag_kinds(db: Session, recipe_id: int) -> list[tuple[int, str]]:
    """(tag_id, kind) for every tag on a recipe."""
    rows = db.execute(
        select(recipe_tags.c.tag_id, recipe_tags.c.kind).where(recipe_tags.c.recipe_id == recipe_id)
    )
    return [(tag_id, kind) for tag_id, kind in rows]


def _apply_recipe(db: Session, user_id: int, recipe: Recipe, value: str, sign: int) -> None:
    if value == LIKE:
        if recipe.creator_id is not None:
            _bump(db, user_id, ENTITY_CREATOR, recipe.creator_id, sign, 0)
        for tag_id, _kind in recipe_tag_kinds(db, recipe.id):
            _bump(db, user_id, ENTITY_TAG, tag_id, sign, 0)
    elif value == DISLIKE:
        if recipe.creator_id is not None:
            _bump(db, user_id, ENTITY_CREATOR, recipe.creator_id, 0, sign)
        for tag_id, kind in recipe_tag_kinds(db, recipe.id):
            if kind in DISLIKED_RECIPE_TAG_KINDS:
                _bump(db, user_id, ENTITY_TAG, tag_id, 0, sign)


def change_recipe_verdict(
    db: Session, user_id: int, recipe: Recipe, old: str | None, new: str | None
) -> None:
    """Like change_verdict, for a recipe. No commit."""
    if old == new:
        return
    if old is not None:
        _apply_recipe(db, user_id, recipe, old, -1)
    if new is not None:
        _apply_recipe(db, user_id, recipe, new, +1)
    db.flush()


def _likes_dislikes(value_column):  # type: ignore[no-untyped-def]
    return (
        func.sum(case((value_column == LIKE, 1), else_=0)),
        func.sum(case((value_column == DISLIKE, 1), else_=0)),
    )


def recompute(db: Session, entity_type: str, entity_ids: Iterable[int]) -> None:
    """Rebuild every user's score for these creators or tags from their verdicts on
    videos and recipes.

    Used when the admin changes what they cover (re-tag, merge, delete). No commit.
    """
    ids = {i for i in entity_ids if i is not None}
    if not ids:
        return
    db.flush()
    db.execute(delete(Score).where(Score.entity_type == entity_type, Score.entity_id.in_(ids)))
    totals: dict[tuple[int, int], list[int]] = defaultdict(lambda: [0, 0])
    if entity_type == ENTITY_TAG:
        queries = [
            select(Verdict.user_id, video_tags.c.tag_id, func.count(), literal(0))
            .join(video_tags, video_tags.c.video_id == Verdict.video_id)
            .where(Verdict.value == LIKE, video_tags.c.tag_id.in_(ids))
            .group_by(Verdict.user_id, video_tags.c.tag_id),
            select(RecipeVerdict.user_id, recipe_tags.c.tag_id, func.count(), literal(0))
            .join(recipe_tags, recipe_tags.c.recipe_id == RecipeVerdict.recipe_id)
            .where(RecipeVerdict.value == LIKE, recipe_tags.c.tag_id.in_(ids))
            .group_by(RecipeVerdict.user_id, recipe_tags.c.tag_id),
            select(RecipeVerdict.user_id, recipe_tags.c.tag_id, literal(0), func.count())
            .join(recipe_tags, recipe_tags.c.recipe_id == RecipeVerdict.recipe_id)
            .where(
                RecipeVerdict.value == DISLIKE,
                recipe_tags.c.tag_id.in_(ids),
                recipe_tags.c.kind.in_(DISLIKED_RECIPE_TAG_KINDS),
            )
            .group_by(RecipeVerdict.user_id, recipe_tags.c.tag_id),
        ]
    else:
        queries = [
            select(Verdict.user_id, Video.creator_id, *_likes_dislikes(Verdict.value))
            .join(Video, Video.id == Verdict.video_id)
            .where(Video.creator_id.in_(ids))
            .group_by(Verdict.user_id, Video.creator_id),
            select(RecipeVerdict.user_id, Recipe.creator_id, *_likes_dislikes(RecipeVerdict.value))
            .join(Recipe, Recipe.id == RecipeVerdict.recipe_id)
            .where(Recipe.creator_id.in_(ids))
            .group_by(RecipeVerdict.user_id, Recipe.creator_id),
        ]
    for query in queries:
        for user_id, entity_id, likes, dislikes in db.execute(query):
            total = totals[(user_id, entity_id)]
            total[0] += int(likes or 0)
            total[1] += int(dislikes or 0)
    for (user_id, entity_id), (likes, dislikes) in totals.items():
        row = Score(
            user_id=user_id,
            entity_type=entity_type,
            entity_id=entity_id,
            likes=likes,
            dislikes=dislikes,
        )
        _rescore(row)
        db.add(row)
    db.flush()


@dataclass
class Taste:
    """A user's scores, loaded once per feed request."""

    creators: dict[int, float]
    tags: dict[int, float]

    def video_preference(self, creator_id: int | None, tag_ids: Iterable[int]) -> float:
        creator = self.creators.get(creator_id) if creator_id is not None else None
        tags = [self.tags.get(t, NEUTRAL_TAG) for t in tag_ids]
        return preference(creator, tags)


def load_taste(db: Session, user_id: int) -> Taste:
    creators: dict[int, float] = {}
    tags: dict[int, float] = {}
    for row in db.scalars(select(Score).where(Score.user_id == user_id)):
        (creators if row.entity_type == ENTITY_CREATOR else tags)[row.entity_id] = row.score
    return Taste(creators, tags)
