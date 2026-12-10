"""The Taste screen: hiding creators and tags for yourself, and finding them.

A hidden creator or tag drops out of your main feed and your moods. Collections,
history and feeds you open on purpose (a creator's or tag's own feed) still show
everything, so nothing you saved disappears.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from sqlalchemy import ColumnElement, and_, delete, func, null, or_, select
from sqlalchemy.orm import Session

from app.models import (
    ENTITY_CREATOR,
    ENTITY_TAG,
    Creator,
    HiddenEntity,
    Recipe,
    Tag,
    Video,
    recipe_tags,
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


def visible_ids(
    db: Session, rule: visibility.Rule, entity_type: str, ids: Iterable[int]
) -> set[int]:
    """Which of these creators or tags this viewer may see by name: a creator that isn't
    hidden, on a source they can see; a tag that isn't hidden, on a video or recipe they
    can see. Everything else stays nameless to them (feed titles, moods, Taste)."""
    from app.services.feed import visible_videos  # feed imports this module
    from app.services.recipes import visible_recipes

    wanted = set(ids)
    if not wanted:
        return set()
    if entity_type == ENTITY_CREATOR:
        rows = db.execute(
            select(Creator.id, Creator.source_id).where(
                Creator.id.in_(wanted), Creator.is_hidden.is_(False)
            )
        )
        return {id_ for id_, source_id in rows if rule.allows(source_id)}
    if entity_type != ENTITY_TAG:
        raise TasteError(f"Unknown type {entity_type!r}.")
    shown = set(db.scalars(select(Tag.id).where(Tag.id.in_(wanted), Tag.is_hidden.is_(False))))
    if not shown:
        return set()
    on_videos = (
        visible_videos(rule)
        .join(video_tags, video_tags.c.video_id == Video.id)
        .where(video_tags.c.tag_id.in_(shown))
        .with_only_columns(video_tags.c.tag_id)
        .distinct()
    )
    found = set(db.scalars(on_videos))
    rest = shown - found
    if rest:
        on_recipes = (
            visible_recipes(rule)
            .join(recipe_tags, recipe_tags.c.recipe_id == Recipe.id)
            .where(recipe_tags.c.tag_id.in_(rest))
            .with_only_columns(recipe_tags.c.tag_id)
            .distinct()
        )
        found |= set(db.scalars(on_recipes))
    return found


def is_visible(db: Session, rule: visibility.Rule, entity_type: str, entity_id: int) -> bool:
    return entity_id in visible_ids(db, rule, entity_type, [entity_id])


def hide(
    db: Session,
    user_id: int,
    entity_type: str,
    entity_id: int,
    rule: visibility.Rule | None = None,
) -> None:
    """Hide a creator or tag for yourself. With a rule, only ones you can see."""
    model = _model(entity_type)
    if db.get(model, entity_id) is None:
        raise TasteError(f"Unknown {entity_type}.")
    if rule is not None and not is_visible(db, rule, entity_type, entity_id):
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


def list_hidden(
    db: Session, user_id: int, rule: visibility.Rule | None = None
) -> list[tuple[str, int, str]]:
    """(entity_type, entity_id, name), newest first. With a rule, only the ones the
    viewer can still see (the rest stay hidden, but nameless)."""
    result = []
    for entity_type in ENTITY_TYPES:
        model = _model(entity_type)
        rows = list(
            db.execute(
                select(HiddenEntity.entity_id, model.name, HiddenEntity.created_at)
                .join(model, model.id == HiddenEntity.entity_id)
                .where(HiddenEntity.user_id == user_id, HiddenEntity.entity_type == entity_type)
            )
        )
        if rule is not None:
            seen = visible_ids(db, rule, entity_type, [id_ for id_, _, _ in rows])
            rows = [row for row in rows if row[0] in seen]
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
) -> list[tuple[int, str, str | None, int, int]]:
    """Creators or tags on videos or recipes this viewer can see:
    (id, name, handle, video count, recipe count).

    Most items first. Filters by name (and handle) when a query is given.
    """
    from app.services.feed import visible_videos  # feed imports this module
    from app.services.recipes import visible_recipes

    limit = max(1, min(limit, 100))
    videos = visible_videos(rule).with_only_columns(Video.id, Video.creator_id).subquery()
    recipes = visible_recipes(rule).with_only_columns(Recipe.id, Recipe.creator_id).subquery()
    needle = query.strip().lower()
    if entity_type == ENTITY_CREATOR:
        video_n = select(videos.c.creator_id.label("id"), func.count().label("n")).group_by(
            videos.c.creator_id
        )
        recipe_n = select(recipes.c.creator_id.label("id"), func.count().label("n")).group_by(
            recipes.c.creator_id
        )
        entity, columns = Creator, (Creator.id, Creator.name, Creator.handle)
        order_name: ColumnElement[str] = func.lower(Creator.name)
    elif entity_type == ENTITY_TAG:
        video_n = (
            select(video_tags.c.tag_id.label("id"), func.count().label("n"))
            .join(videos, videos.c.id == video_tags.c.video_id)
            .group_by(video_tags.c.tag_id)
        )
        recipe_n = (
            select(recipe_tags.c.tag_id.label("id"), func.count().label("n"))
            .join(recipes, recipes.c.id == recipe_tags.c.recipe_id)
            .group_by(recipe_tags.c.tag_id)
        )
        entity, columns = Tag, (Tag.id, Tag.name, null())
        order_name = Tag.name
    else:
        raise TasteError(f"Unknown type {entity_type!r}.")
    v, r = video_n.subquery(), recipe_n.subquery()
    v_count = func.coalesce(v.c.n, 0)
    r_count = func.coalesce(r.c.n, 0)
    stmt = (
        select(*columns, v_count, r_count)
        .outerjoin(v, v.c.id == entity.id)
        .outerjoin(r, r.c.id == entity.id)
        .where(entity.is_hidden.is_(False), (v_count + r_count) > 0)
    )
    if needle and entity_type == ENTITY_CREATOR:
        stmt = stmt.where(
            or_(
                func.lower(Creator.name).contains(needle, autoescape=True),
                func.lower(func.coalesce(Creator.handle, "")).contains(needle, autoescape=True),
            )
        )
    elif needle:
        stmt = stmt.where(Tag.name.contains(needle.lstrip("#"), autoescape=True))
    stmt = stmt.order_by((v_count + r_count).desc(), order_name).limit(limit)
    return [tuple(row) for row in db.execute(stmt)]  # type: ignore[misc]


def feed_title(
    db: Session, rule: visibility.Rule, flt: Any, models: dict[str, type[Any]]
) -> str | None:
    """A filtered feed's title: the creator's, tag's, source's, mood's or collection's
    name. None for a creator, tag or source the viewer can't see, so a feed link never
    reveals a name they shouldn't know. (Moods and collections are already their own.)
    A search: the names of the ones they can see, joined with ' + '."""
    if flt.kind == "search":
        parts = [(ENTITY_TAG, tag_id) for tag_id in flt.tags]
        if flt.id:
            parts.insert(0, (ENTITY_CREATOR, flt.id))
        names = [feed_title(db, rule, type(flt)(kind, eid), models) for kind, eid in parts]
        return " + ".join(n for n in names if n) or None
    if flt.kind in (ENTITY_CREATOR, ENTITY_TAG) and not is_visible(db, rule, flt.kind, flt.id):
        return None
    if flt.kind == "source" and not rule.allows(flt.id):
        return None
    entity = db.get(models[flt.kind], flt.id)
    title = getattr(entity, "name", None)
    if title is None:
        return None
    if flt.kind == ENTITY_TAG:
        return f"#{title}"
    icon = getattr(entity, "icon", None)
    return f"{icon} {title}" if flt.kind == "mood" and icon else title
