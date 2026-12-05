"""The Taste screen: hiding creators and tags for yourself, and finding them.

A hidden creator or tag drops out of your main feed and your moods. Collections,
history and feeds you open on purpose (a creator's or tag's own feed) still show
everything, so nothing you saved disappears.
"""

from __future__ import annotations

from sqlalchemy import ColumnElement, and_, delete, func, null, or_, select
from sqlalchemy.orm import Session

from app.models import (
    ENTITY_CREATOR,
    ENTITY_TAG,
    Creator,
    HiddenEntity,
    Tag,
    Video,
    video_tags,
)
from app.services import visibility

ENTITY_TYPES = (ENTITY_CREATOR, ENTITY_TAG)
SEARCH_LIMIT = 30


class TasteError(ValueError):
    pass


def _model(entity_type: str) -> type[Creator] | type[Tag]:
    if entity_type == ENTITY_CREATOR:
        return Creator
    if entity_type == ENTITY_TAG:
        return Tag
    raise TasteError(f"Unknown type {entity_type!r}.")


def hide(db: Session, user_id: int, entity_type: str, entity_id: int) -> None:
    model = _model(entity_type)
    if db.get(model, entity_id) is None:
        raise TasteError(f"Unknown {entity_type}.")
    if db.get(HiddenEntity, (user_id, entity_type, entity_id)) is None:
        db.add(HiddenEntity(user_id=user_id, entity_type=entity_type, entity_id=entity_id))
        db.commit()


def unhide(db: Session, user_id: int, entity_type: str, entity_id: int) -> None:
    _model(entity_type)
    db.execute(
        delete(HiddenEntity).where(
            HiddenEntity.user_id == user_id,
            HiddenEntity.entity_type == entity_type,
            HiddenEntity.entity_id == entity_id,
        )
    )
    db.commit()


def hidden_ids(db: Session, user_id: int, entity_type: str) -> set[int]:
    return set(
        db.scalars(
            select(HiddenEntity.entity_id).where(
                HiddenEntity.user_id == user_id, HiddenEntity.entity_type == entity_type
            )
        )
    )


def list_hidden(db: Session, user_id: int) -> list[tuple[str, int, str]]:
    """(entity_type, entity_id, name), newest first."""
    result = []
    for entity_type in ENTITY_TYPES:
        model = _model(entity_type)
        rows = db.execute(
            select(HiddenEntity.entity_id, model.name, HiddenEntity.created_at)
            .join(model, model.id == HiddenEntity.entity_id)
            .where(HiddenEntity.user_id == user_id, HiddenEntity.entity_type == entity_type)
        )
        result.extend((entity_type, id_, name, when) for id_, name, when in rows)
    result.sort(key=lambda row: row[3], reverse=True)
    return [(entity_type, id_, name) for entity_type, id_, name, _ in result]


def not_hidden_by(user_id: int) -> ColumnElement[bool]:
    """SQL condition: the video's creator and tags aren't hidden by this user."""
    creators = select(HiddenEntity.entity_id).where(
        HiddenEntity.user_id == user_id, HiddenEntity.entity_type == ENTITY_CREATOR
    )
    tags = select(HiddenEntity.entity_id).where(
        HiddenEntity.user_id == user_id, HiddenEntity.entity_type == ENTITY_TAG
    )
    return and_(
        or_(Video.creator_id.is_(None), Video.creator_id.not_in(creators)),
        ~Video.tags.any(Tag.id.in_(tags)),
    )


def search(
    db: Session,
    rule: visibility.Rule,
    entity_type: str,
    query: str = "",
    limit: int = SEARCH_LIMIT,
) -> list[tuple[int, str, str | None, int]]:
    """Creators or tags with videos this viewer can see: (id, name, handle, video count).

    Most videos first. Filters by name (and handle) when a query is given.
    """
    from app.services.feed import visible_videos  # feed imports this module

    limit = max(1, min(limit, 100))
    videos = visible_videos(rule).with_only_columns(Video.id, Video.creator_id).subquery()
    needle = query.strip().lower()
    count = func.count(videos.c.id).label("n")
    if entity_type == ENTITY_CREATOR:
        stmt = (
            select(Creator.id, Creator.name, Creator.handle, count)
            .join(videos, videos.c.creator_id == Creator.id)
            .where(Creator.is_hidden.is_(False))
            .group_by(Creator.id)
        )
        if needle:
            stmt = stmt.where(
                or_(
                    func.lower(Creator.name).contains(needle, autoescape=True),
                    func.lower(func.coalesce(Creator.handle, "")).contains(needle, autoescape=True),
                )
            )
        order = (count.desc(), func.lower(Creator.name))
    elif entity_type == ENTITY_TAG:
        stmt = (
            select(Tag.id, Tag.name, null(), count)
            .join(video_tags, video_tags.c.tag_id == Tag.id)
            .join(videos, videos.c.id == video_tags.c.video_id)
            .where(Tag.is_hidden.is_(False))
            .group_by(Tag.id)
        )
        if needle:
            stmt = stmt.where(Tag.name.contains(needle.lstrip("#"), autoescape=True))
        order = (count.desc(), Tag.name)
    else:
        raise TasteError(f"Unknown type {entity_type!r}.")
    return [tuple(row) for row in db.execute(stmt.order_by(*order).limit(limit))]  # type: ignore[misc]
