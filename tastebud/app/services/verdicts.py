"""Verdicts (like / dislike), views, and the 'watched' rule.

A video counts as watched for a user once it has a verdict, or has played for at
least WATCHED_SECONDS. Watched videos leave the main feed but stay reachable
through collections, filtered feeds and history.
"""

from __future__ import annotations

from sqlalchemy import Select, or_, select
from sqlalchemy.orm import Session

from app.config import Settings
from app.db import utcnow
from app.models import VERDICT_VALUES, User, Verdict, Video, View
from app.services import collections, scoring


class VerdictError(ValueError):
    pass


def get_verdict(db: Session, user_id: int, video_id: int) -> Verdict | None:
    return db.get(Verdict, (user_id, video_id))


def verdicts_for(db: Session, user_id: int, video_ids: list[int]) -> dict[int, str]:
    if not video_ids:
        return {}
    rows = db.execute(
        select(Verdict.video_id, Verdict.value).where(
            Verdict.user_id == user_id, Verdict.video_id.in_(video_ids)
        )
    )
    return {video_id: value for video_id, value in rows}


def set_verdict(db: Session, user: User, video: Video, value: str) -> str | None:
    """Like or dislike. Returns the previous verdict (for undo)."""
    if value not in VERDICT_VALUES:
        raise VerdictError(f"Unknown verdict {value!r}.")
    row = get_verdict(db, user.id, video.id)
    old = row.value if row else None
    if old == value:
        return old
    if row is None:
        db.add(Verdict(user_id=user.id, video_id=video.id, value=value))
    else:
        row.value = value
        row.updated_at = utcnow()
    scoring.change_verdict(db, user.id, video, old, value)
    _sync_liked(db, user.id, video.id, liked=value == "like")
    db.commit()
    return old


def clear_verdict(db: Session, user: User, video: Video) -> str | None:
    """Remove the verdict. Returns what it was."""
    row = get_verdict(db, user.id, video.id)
    if row is None:
        return None
    old = row.value
    db.delete(row)
    scoring.change_verdict(db, user.id, video, old, None)
    _sync_liked(db, user.id, video.id, liked=False)
    db.commit()
    return old


def _sync_liked(db: Session, user_id: int, video_id: int, *, liked: bool) -> None:
    liked_collection = collections.liked_collection(db, user_id)
    if liked:
        collections.add_item(db, liked_collection, video_id)
    else:
        collections.remove_item(db, liked_collection, video_id)


def record_view(
    db: Session,
    user: User,
    video: Video,
    watched_s: float,
    completed: bool,
    settings: Settings,
    passed: bool = False,
) -> bool:
    """Record play time (keeps the longest). Returns True if the video now counts as watched."""
    row = db.get(View, (user.id, video.id))
    if row is None:
        row = View(user_id=user.id, video_id=video.id, watched_s=0.0, completed=False)
        db.add(row)
    row.watched_s = max(row.watched_s or 0.0, max(0.0, watched_s))
    row.completed = bool(row.completed or completed)
    row.passed = bool(row.passed or passed)
    row.last_viewed_at = utcnow()
    db.commit()
    return (
        row.watched_s >= settings.watched_seconds
        or row.completed
        or row.passed
        or (get_verdict(db, user.id, video.id) is not None)
    )


def watched_video_ids(user_id: int, settings: Settings) -> Select[tuple[int]]:
    """A subquery of the video ids this user has watched."""
    viewed = select(View.video_id).where(
        View.user_id == user_id,
        or_(
            View.watched_s >= settings.watched_seconds,
            View.completed.is_(True),
            View.passed.is_(True),
        ),
    )
    judged = select(Verdict.video_id).where(Verdict.user_id == user_id)
    return viewed.union(judged)
