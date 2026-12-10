"""Moods: smart groups built from rules (CLAUDE.md section 4).

A video is in a mood when its creator, or any of its tags, is one of the mood's
rules. "Comfort food" might be the tags curry, pie and stew plus the creator
andy_cooks. Moods are per user. Collections are lists; moods are rules.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from sqlalchemy import ColumnElement, and_, false, func, not_, or_, select, true
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models import (
    ENTITY_CREATOR,
    ENTITY_TAG,
    MOOD_EXCLUDE,
    MOOD_FOLLOWING,
    MOOD_MODES,
    Creator,
    Mood,
    MoodRule,
    Tag,
    Video,
)

MAX_NAME = 60
MAX_ICON = 16
MAX_RULES = 100
MAX_MOODS = 100
ENTITY_TYPES = (ENTITY_CREATOR, ENTITY_TAG)
FOLLOWING_NAME = "Following"


class MoodError(ValueError):
    pass


class MoodNotFoundError(LookupError):
    pass


def get_owned(db: Session, user_id: int, mood_id: int) -> Mood:
    mood = db.get(Mood, mood_id)
    if mood is None or mood.user_id != user_id:
        raise MoodNotFoundError
    return mood


def ensure_following(db: Session, user_id: int) -> Mood:
    """The user's built-in Following mood (the creators they follow), made if missing.
    No commit."""
    mood = db.scalar(select(Mood).where(Mood.user_id == user_id, Mood.kind == MOOD_FOLLOWING))
    if mood is not None:
        return mood
    first = db.scalar(select(func.min(Mood.sort_order)).where(Mood.user_id == user_id))
    name = FOLLOWING_NAME
    if _name_taken(db, user_id, name):
        name = "Followed creators"
    mood = Mood(
        user_id=user_id,
        name=name,
        icon="",
        kind=MOOD_FOLLOWING,
        new_only=True,
        sort_order=(first if first is not None else 1) - 1,
    )
    db.add(mood)
    db.flush()
    return mood


def list_moods(db: Session, user_id: int) -> list[Mood]:
    return list(
        db.scalars(select(Mood).where(Mood.user_id == user_id).order_by(Mood.sort_order, Mood.id))
    )


def rule_names(db: Session, moods: Iterable[Mood]) -> dict[tuple[str, int], str]:
    """Display names for every rule in these moods."""
    wanted: dict[str, set[int]] = {ENTITY_CREATOR: set(), ENTITY_TAG: set()}
    for mood in moods:
        for rule in mood.rules:
            wanted[rule.entity_type].add(rule.entity_id)
    names: dict[tuple[str, int], str] = {}
    if wanted[ENTITY_CREATOR]:
        for id_, name in db.execute(
            select(Creator.id, Creator.name).where(Creator.id.in_(wanted[ENTITY_CREATOR]))
        ):
            names[(ENTITY_CREATOR, id_)] = name
    if wanted[ENTITY_TAG]:
        for id_, name in db.execute(select(Tag.id, Tag.name).where(Tag.id.in_(wanted[ENTITY_TAG]))):
            names[(ENTITY_TAG, id_)] = name
    return names


def _clean(name: str | None, icon: str | None) -> tuple[str | None, str | None]:
    if name is not None:
        name = " ".join(name.split())
        if not name:
            raise MoodError("Give the mood a name.")
        if len(name) > MAX_NAME:
            raise MoodError(f"Names can be at most {MAX_NAME} characters.")
    if icon is not None:
        icon = icon.strip()
        if len(icon) > MAX_ICON:
            raise MoodError("Use a single emoji for the icon.")
    return name, icon


def _check_rules(db: Session, rules: Iterable[tuple[str, int]]) -> set[tuple[str, int]]:
    wanted = set(rules)
    if len(wanted) > MAX_RULES:
        raise MoodError(f"A mood can have at most {MAX_RULES} creators and tags.")
    for entity_type in ENTITY_TYPES:
        ids = {entity_id for kind, entity_id in wanted if kind == entity_type}
        if not ids:
            continue
        model = Creator if entity_type == ENTITY_CREATOR else Tag
        found = set(db.scalars(select(model.id).where(model.id.in_(ids))))
        if found != ids:
            raise MoodError(f"Unknown {entity_type}: {sorted(ids - found)}.")
    return wanted


def _name_taken(db: Session, user_id: int, name: str, except_id: int | None = None) -> bool:
    query = select(Mood.id).where(Mood.user_id == user_id, func.lower(Mood.name) == name.lower())
    if except_id is not None:
        query = query.where(Mood.id != except_id)
    return db.scalar(query) is not None


def _check_sort(feed_sort: str | None) -> None:
    if feed_sort == "added":
        raise MoodError("Moods can't be sorted by date added.")


def _check_mode(mode: str | None) -> None:
    if mode is not None and mode not in MOOD_MODES:
        raise MoodError(f"Unknown mood mode {mode!r}.")


def create_mood(
    db: Session,
    user_id: int,
    name: str,
    icon: str = "",
    rules: Iterable[tuple[str, int]] = (),
    feed_sort: str | None = None,
    new_only: bool = True,
    mode: str | None = None,
) -> Mood:
    _check_sort(feed_sort)
    _check_mode(mode)
    clean_name, clean_icon = _clean(name, icon)
    assert clean_name is not None
    if _name_taken(db, user_id, clean_name):
        raise MoodError("You already have a mood with that name.")
    if (db.scalar(select(func.count()).where(Mood.user_id == user_id)) or 0) >= MAX_MOODS:
        raise MoodError("That's too many moods.")
    wanted = _check_rules(db, rules)
    last = db.scalar(select(func.max(Mood.sort_order)).where(Mood.user_id == user_id))
    mood = Mood(
        user_id=user_id,
        name=clean_name,
        icon=clean_icon or "",
        sort_order=(last if last is not None else -1) + 1,
        rules=[MoodRule(entity_type=kind, entity_id=entity_id) for kind, entity_id in wanted],
        feed_sort=feed_sort,
        new_only=new_only,
    )
    if mode is not None:
        mood.mode = mode
    db.add(mood)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise MoodError("You already have a mood with that name.") from None
    return mood


def update_mood(
    db: Session,
    mood: Mood,
    *,
    name: str | None = None,
    icon: str | None = None,
    sort_order: int | None = None,
    rules: Iterable[tuple[str, int]] | None = None,
    feed_sort: str | None = None,
    new_only: bool | None = None,
    mode: str | None = None,
) -> Mood:
    _check_sort(feed_sort)
    _check_mode(mode)
    clean_name, clean_icon = _clean(name, icon)
    if mood.kind == MOOD_FOLLOWING and (
        (clean_name is not None and clean_name != mood.name)
        or rules is not None
        or (mode is not None and mode != mood.mode)
    ):
        raise MoodError("Following is kept up to date with the creators you follow.")
    if clean_name is not None and clean_name != mood.name:
        if _name_taken(db, mood.user_id, clean_name, except_id=mood.id):
            raise MoodError("You already have a mood with that name.")
        mood.name = clean_name
    if clean_icon is not None:
        mood.icon = clean_icon
    if sort_order is not None:
        mood.sort_order = sort_order
    if feed_sort is not None:
        mood.feed_sort = feed_sort
    if new_only is not None:
        mood.new_only = new_only
    if mode is not None:
        mood.mode = mode
    if rules is not None:
        wanted = _check_rules(db, rules)
        current = {(r.entity_type, r.entity_id): r for r in mood.rules}
        for key, rule in current.items():
            if key not in wanted:
                mood.rules.remove(rule)
        for kind, entity_id in wanted - set(current):
            mood.rules.append(MoodRule(entity_type=kind, entity_id=entity_id))
    db.commit()
    return mood


def delete_mood(db: Session, mood: Mood) -> None:
    if mood.kind == MOOD_FOLLOWING:
        raise MoodError("Following is built in and can't be deleted.")
    db.delete(mood)
    db.commit()


def matches(mood: Mood, model: Any = Video) -> ColumnElement[bool]:
    """SQL condition: the video (or recipe, with model=Recipe) has one of the mood's
    creators or tags, whatever the mood's mode."""
    creators = [r.entity_id for r in mood.rules if r.entity_type == ENTITY_CREATOR]
    tags = [r.entity_id for r in mood.rules if r.entity_type == ENTITY_TAG]
    parts: list[ColumnElement[bool]] = []
    if creators:
        # NOT NULL first, so an exclusionary mood keeps videos without a creator.
        parts.append(and_(model.creator_id.is_not(None), model.creator_id.in_(creators)))
    if tags:
        parts.append(model.tags.any(Tag.id.in_(tags)))
    return or_(*parts) if parts else false()


def clause(mood: Mood, model: Any = Video) -> ColumnElement[bool]:
    """SQL condition: the video (or recipe, with model=Recipe) is in this mood. An
    exclusionary mood holds everything except its creators and tags (and with no rules,
    everything); an empty ordinary mood holds nothing."""
    if mood.mode == MOOD_EXCLUDE:
        return not_(matches(mood, model)) if mood.rules else true()
    return matches(mood, model)
