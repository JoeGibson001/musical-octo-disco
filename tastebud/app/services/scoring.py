"""Taste scores (CLAUDE.md section 5). All the formulas live here so they're easy to tune.

- A like adds to the video's creator and every one of its tags.
- A dislike counts against the creator only. Tags are never marked down.
- Changing or removing a verdict reverses the old effect first.

Creator score: smoothed like ratio (likes + 1) / (likes + dislikes + 2), so an
unseen creator is 0.5. Tag score: tags only collect likes, so a saturating
count 1 - 1 / (1 + likes / k): 0 is neutral and it climbs towards 1.

A video's preference blends its creator's score with its best few tag scores.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

from sqlalchemy import case, delete, func, literal, select
from sqlalchemy.orm import Session

from app.models import DISLIKE, ENTITY_CREATOR, ENTITY_TAG, LIKE, Score, Verdict, Video
from app.models.media import video_tags


@dataclass(frozen=True)
class ScoringWeights:
    tag_k: float = 3.0  # likes for a tag to reach 0.5
    creator: float = 0.6  # share of the preference from the creator
    tags: float = 0.4  # share from the tags
    top_tags: int = 3  # how many of the video's best tags count


WEIGHTS = ScoringWeights()
NEUTRAL_CREATOR = 0.5
NEUTRAL_TAG = 0.0


def creator_score(likes: int, dislikes: int) -> float:
    return (likes + 1) / (likes + dislikes + 2)


def tag_score(likes: int, weights: ScoringWeights = WEIGHTS) -> float:
    return 1 - 1 / (1 + likes / weights.tag_k)


def preference(
    creator: float | None, tags: Iterable[float], weights: ScoringWeights = WEIGHTS
) -> float:
    """0..1. Unknown creators count as neutral (0.5); unknown tags as 0."""
    best = sorted(tags, reverse=True)[: weights.top_tags]
    tag_part = sum(best) / weights.top_tags if best else 0.0
    creator_part = NEUTRAL_CREATOR if creator is None else creator
    return weights.creator * creator_part + weights.tags * tag_part


def _rescore(row: Score) -> None:
    if row.entity_type == ENTITY_CREATOR:
        row.score = creator_score(row.likes, row.dislikes)
    else:
        row.score = tag_score(row.likes)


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


def recompute(db: Session, entity_type: str, entity_ids: Iterable[int]) -> None:
    """Rebuild every user's score for these creators or tags from their verdicts.

    Used when the admin changes which videos they cover (re-tag, merge, delete). No commit.
    """
    ids = {i for i in entity_ids if i is not None}
    if not ids:
        return
    db.flush()
    db.execute(delete(Score).where(Score.entity_type == entity_type, Score.entity_id.in_(ids)))
    if entity_type == ENTITY_TAG:
        rows = db.execute(
            select(Verdict.user_id, video_tags.c.tag_id, func.count(), literal(0))
            .join(video_tags, video_tags.c.video_id == Verdict.video_id)
            .where(Verdict.value == LIKE, video_tags.c.tag_id.in_(ids))
            .group_by(Verdict.user_id, video_tags.c.tag_id)
        )
    else:
        rows = db.execute(
            select(
                Verdict.user_id,
                Video.creator_id,
                func.sum(case((Verdict.value == LIKE, 1), else_=0)),
                func.sum(case((Verdict.value == DISLIKE, 1), else_=0)),
            )
            .join(Video, Video.id == Verdict.video_id)
            .where(Video.creator_id.in_(ids))
            .group_by(Verdict.user_id, Video.creator_id)
        )
    for user_id, entity_id, likes, dislikes in rows:
        row = Score(
            user_id=user_id,
            entity_type=entity_type,
            entity_id=entity_id,
            likes=int(likes or 0),
            dislikes=int(dislikes or 0),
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
