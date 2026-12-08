"""Following creators (requesters and up).

Following a creator fetches their latest videos straight away (an import with origin
"follow") and makes sure an importer watch keeps checking them (a creator watch with
origin "follow", or the watch that's already there). They go into the user's built-in
Following mood, and the main feed leans towards them (services/ranking.py).

Unfollowing takes them out of the mood. When nobody follows them any more, a watch that
was made for following is removed; a watch someone added by hand stays.
"""

from __future__ import annotations

import logging
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.models import ENTITY_CREATOR, Creator, Follow, MoodRule, Source, User
from app.services import moods, sources
from app.services.importer_client import ImporterClient, ImporterError

log = logging.getLogger(__name__)

ORIGIN_FOLLOW = "follow"


@dataclass(frozen=True)
class WatchResult:
    """What happened at the importer (all None when it wasn't asked or couldn't help)."""

    watch_id: int | None = None
    job_id: int | None = None
    removed: bool = False
    note: str | None = None


def followed_ids(db: Session, user_id: int) -> set[int]:
    return set(db.scalars(select(Follow.creator_id).where(Follow.user_id == user_id)))


def is_following(db: Session, user_id: int, creator_id: int) -> bool:
    return db.get(Follow, (user_id, creator_id)) is not None


def follower_count(db: Session, creator_id: int) -> int:
    return db.scalar(select(func.count()).where(Follow.creator_id == creator_id)) or 0


def list_followed(db: Session, user_id: int) -> list[tuple[Creator, Follow]]:
    rows = db.execute(
        select(Creator, Follow)
        .join(Follow, Follow.creator_id == Creator.id)
        .where(Follow.user_id == user_id)
        .order_by(Follow.created_at.desc(), Creator.id)
    )
    return [(c, f) for c, f in rows.tuples()]


def follow(db: Session, user: User, creator: Creator) -> bool:
    """Follow and add them to the Following mood. False if already following."""
    mood = moods.ensure_following(db, user.id)
    if not any(r.entity_type == ENTITY_CREATOR and r.entity_id == creator.id for r in mood.rules):
        mood.rules.append(MoodRule(entity_type=ENTITY_CREATOR, entity_id=creator.id))
    if is_following(db, user.id, creator.id):
        db.commit()
        return False
    db.add(Follow(user_id=user.id, creator_id=creator.id))
    db.commit()
    return True


def unfollow(db: Session, user: User, creator_id: int) -> bool:
    """Stop following and take them out of the Following mood. False if not following."""
    mood = moods.ensure_following(db, user.id)
    for rule in list(mood.rules):
        if rule.entity_type == ENTITY_CREATOR and rule.entity_id == creator_id:
            mood.rules.remove(rule)
    found = db.execute(
        delete(Follow).where(Follow.user_id == user.id, Follow.creator_id == creator_id)
    ).rowcount
    db.commit()
    return bool(found)


def merge_creators(db: Session, target_id: int, source_ids: Iterable[int]) -> None:
    """Follows of merged creators move to the kept one (the Following mood's rules move
    with every other mood rule). No commit."""
    ids = set(source_ids)
    have = set(db.scalars(select(Follow.user_id).where(Follow.creator_id == target_id)))
    for row in db.scalars(select(Follow).where(Follow.creator_id.in_(ids))).all():
        if row.user_id in have:
            db.delete(row)
        else:
            row.creator_id = target_id
            have.add(row.user_id)
    db.flush()


def _watch_url(source: Source, creator: Creator) -> str:
    return sources.build_watch_url(source, "creator", creator.handle or creator.name)


def _find_watch(importer: ImporterClient, url: str) -> dict[str, Any] | None:
    return next((w for w in importer.list_watches() if w.get("url") == url), None)


def start_watching(
    importer: ImporterClient, source: Source, creator: Creator, username: str, limit: int
) -> WatchResult:
    """Make sure a watch checks the creator, and fetch their latest videos now."""
    try:
        url = _watch_url(source, creator)
    except sources.SourceError as exc:
        return WatchResult(note=str(exc))
    name = creator.handle or creator.name
    try:
        watch = _find_watch(importer, url)
        if watch is None:
            watch = importer.create_watch(
                {
                    "kind": "creator",
                    "url": url,
                    "name": name,
                    "platform": source.platform,
                    "source_id": source.id,
                    "label": sources.watch_label(source, "creator", name),
                    "enabled": True,
                    "origin": ORIGIN_FOLLOW,
                }
            )
        elif not watch.get("enabled", True):
            watch = importer.update_watch(watch["id"], {"enabled": True})
        job = importer.start_import(url, limit, origin=ORIGIN_FOLLOW, requested_by=username)
    except ImporterError as exc:
        log.warning("Following creator %s: %s", creator.id, exc.detail)
        return WatchResult(note=f"The importer couldn't start fetching them: {exc.detail}")
    return WatchResult(watch_id=watch.get("id"), job_id=job.get("id"))


def stop_watching(
    db: Session, importer: ImporterClient, source: Source | None, creator: Creator
) -> WatchResult:
    """Remove the creator's follow watch once nobody follows them."""
    if source is None or follower_count(db, creator.id) > 0:
        return WatchResult()
    try:
        url = _watch_url(source, creator)
    except sources.SourceError:
        return WatchResult()
    try:
        watch = _find_watch(importer, url)
        if watch is None or watch.get("origin") != ORIGIN_FOLLOW:
            return WatchResult(watch_id=watch.get("id") if watch else None)
        importer.delete_watch(watch["id"])
    except ImporterError as exc:
        log.warning("Unfollowing creator %s: %s", creator.id, exc.detail)
        return WatchResult(note=f"The importer couldn't remove the watch: {exc.detail}")
    return WatchResult(watch_id=watch["id"], removed=True)
