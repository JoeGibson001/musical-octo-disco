"""The advanced admin page: manage videos, tags and creators (CLAUDE.md section 7).

Like and dislike counts here are from Tastebud's users (verdicts), never the
counts imported from the source site. Super admins see everything, whatever the
visibility rules say; limited admins pass their own rule as `scope` and see only
what is on their sources.

Anything that changes which videos a tag or creator covers (re-tag, merge,
delete) rebuilds the affected users' scores from their verdicts.
"""

from __future__ import annotations

import re
import unicodedata
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

from sqlalchemy import Select, delete, func, insert, select, true, update
from sqlalchemy.orm import Session
from sqlalchemy.sql.elements import ColumnElement

from app.models import (
    DISLIKE,
    ENTITY_CREATOR,
    ENTITY_TAG,
    LIKE,
    VIDEO_HIDDEN,
    VIDEO_READY,
    Creator,
    Follow,
    HiddenEntity,
    MoodRule,
    ObsessionCount,
    Recipe,
    Score,
    Source,
    Tag,
    TagAlias,
    Verdict,
    Video,
    recipe_tags,
)
from app.models.media import video_tags
from app.services import scoring
from app.services.media import get_or_create_tags, normalise_tag, normalise_tags
from app.services.visibility import Rule

MAX_PAGE = 100
MAX_TAGS_PER_VIDEO = 50


class CatalogueError(ValueError):
    """A problem whose message is safe to show."""


class CatalogueNotFoundError(LookupError):
    pass


class CatalogueConflictError(ValueError):
    pass


# --- counts ------------------------------------------------------------------------------


def _video_verdicts(value: str) -> Any:
    return (
        select(Verdict.video_id.label("video_id"), func.count().label("n"))
        .where(Verdict.value == value)
        .group_by(Verdict.video_id)
        .subquery()
    )


def _in_scope(scope: Rule | None, column: Any) -> Any:
    return true() if scope is None else scope.clause(column)


def _tag_counts(scope: Rule | None = None) -> tuple[Any, Any, Any]:
    videos = (
        select(video_tags.c.tag_id.label("tag_id"), func.count().label("n"))
        .join(Video, Video.id == video_tags.c.video_id)
        .where(_in_scope(scope, Video.source_id))
        .group_by(video_tags.c.tag_id)
        .subquery()
    )

    def verdicts(value: str) -> Any:
        return (
            select(video_tags.c.tag_id.label("tag_id"), func.count().label("n"))
            .join(Verdict, Verdict.video_id == video_tags.c.video_id)
            .join(Video, Video.id == video_tags.c.video_id)
            .where(Verdict.value == value, _in_scope(scope, Video.source_id))
            .group_by(video_tags.c.tag_id)
            .subquery()
        )

    return videos, verdicts(LIKE), verdicts(DISLIKE)


def _creator_counts() -> tuple[Any, Any, Any]:
    videos = (
        select(Video.creator_id.label("creator_id"), func.count().label("n"))
        .group_by(Video.creator_id)
        .subquery()
    )

    def verdicts(value: str) -> Any:
        return (
            select(Video.creator_id.label("creator_id"), func.count().label("n"))
            .join(Verdict, Verdict.video_id == Video.id)
            .where(Verdict.value == value)
            .group_by(Video.creator_id)
            .subquery()
        )

    return videos, verdicts(LIKE), verdicts(DISLIKE)


def _order(column: ColumnElement[Any], descending: bool) -> ColumnElement[Any]:
    return column.desc().nulls_last() if descending else column.asc().nulls_last()


def _page(offset: int, limit: int) -> tuple[int, int]:
    return max(offset, 0), min(max(limit, 1), MAX_PAGE)


# --- videos ------------------------------------------------------------------------------


@dataclass
class VideoRow:
    video: Video
    user_likes: int
    user_dislikes: int


VIDEO_SORTS = ("imported", "published", "popularity", "views", "likes", "dislikes", "title")


def list_videos(
    db: Session,
    *,
    q: str = "",
    source_id: int | None = None,
    creator_id: int | None = None,
    tag_id: int | None = None,
    status: str | None = None,
    sort: str = "imported",
    descending: bool = True,
    offset: int = 0,
    limit: int = 50,
    scope: Rule | None = None,
) -> tuple[int, list[VideoRow]]:
    if sort not in VIDEO_SORTS:
        raise CatalogueError(f"Unknown sort {sort!r}.")
    likes, dislikes = _video_verdicts(LIKE), _video_verdicts(DISLIKE)
    like_n = func.coalesce(likes.c.n, 0)
    dislike_n = func.coalesce(dislikes.c.n, 0)
    query: Select[Any] = (
        select(Video, like_n, dislike_n)
        .outerjoin(likes, likes.c.video_id == Video.id)
        .outerjoin(dislikes, dislikes.c.video_id == Video.id)
    )
    if scope is not None:
        query = query.where(scope.clause(Video.source_id))
    if q.strip():
        pattern = f"%{q.strip()}%"
        query = query.where(Video.title.ilike(pattern) | Video.external_id.ilike(pattern))
    if source_id is not None:
        query = query.where(Video.source_id == source_id)
    if creator_id is not None:
        query = query.where(Video.creator_id == creator_id)
    if tag_id is not None:
        query = query.where(Video.tags.any(Tag.id == tag_id))
    if status:
        query = query.where(Video.status == status)
    total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
    columns: dict[str, ColumnElement[Any]] = {
        "imported": Video.imported_at,
        "published": Video.published_at,
        "popularity": Video.popularity,
        "views": Video.view_count,
        "likes": like_n,
        "dislikes": dislike_n,
        "title": func.lower(Video.title),
    }
    offset, limit = _page(offset, limit)
    query = (
        query.order_by(_order(columns[sort], descending), Video.id.desc())
        .offset(offset)
        .limit(limit)
    )
    return total, [VideoRow(v, int(lk), int(dl)) for v, lk, dl in db.execute(query)]


def get_video(db: Session, video_id: int) -> Video:
    video = db.get(Video, video_id)
    if video is None:
        raise CatalogueNotFoundError
    return video


def video_counts(db: Session, video_id: int) -> tuple[int, int]:
    counts = dict(
        db.execute(
            select(Verdict.value, func.count())
            .where(Verdict.video_id == video_id)
            .group_by(Verdict.value)
        ).all()
    )
    return int(counts.get(LIKE, 0)), int(counts.get(DISLIKE, 0))


def update_video(
    db: Session,
    video: Video,
    *,
    title: str | None = None,
    tags: list[str] | None = None,
    status: str | None = None,
) -> Video:
    """Edit the title, replace the tags (re-tag) or hide / unhide a video."""
    if title is not None:
        title = " ".join(title.split())
        if not title:
            raise CatalogueError("The title can't be empty.")
        video.title = title[:1024]
    if tags is not None:
        names = normalise_tags(tags)
        if len(names) > MAX_TAGS_PER_VIDEO:
            raise CatalogueError(f"A video can have at most {MAX_TAGS_PER_VIDEO} tags.")
        before = {t.id for t in video.tags}
        video.tags = get_or_create_tags(db, names)
        db.flush()
        after = {t.id for t in video.tags}
        if before != after:
            scoring.recompute(db, ENTITY_TAG, before | after)
    if status is not None:
        if status not in (VIDEO_READY, VIDEO_HIDDEN):
            raise CatalogueError("A video can be ready or hidden.")
        video.status = status
    db.commit()
    return video


def delete_video(db: Session, video: Video) -> None:
    """Remove the video's rows (verdicts, views, collection items go with it) and rescore.

    The files are deleted by the importer first (see the admin router).
    """
    creator_id = video.creator_id
    tag_ids = {t.id for t in video.tags}
    db.delete(video)
    db.flush()
    scoring.recompute(db, ENTITY_TAG, tag_ids)
    if creator_id is not None:
        scoring.recompute(db, ENTITY_CREATOR, [creator_id])
    db.commit()


# --- tags --------------------------------------------------------------------------------


@dataclass
class TagRow:
    tag: Tag
    videos: int
    user_likes: int
    user_dislikes: int


TAG_SORTS = ("likes", "dislikes", "videos", "name")


def list_tags(
    db: Session,
    *,
    q: str = "",
    sort: str = "likes",
    descending: bool = True,
    hidden: bool | None = None,
    offset: int = 0,
    limit: int = 100,
    scope: Rule | None = None,
) -> tuple[int, list[TagRow]]:
    if sort not in TAG_SORTS:
        raise CatalogueError(f"Unknown sort {sort!r}.")
    videos, likes, dislikes = _tag_counts(scope)
    counts = (
        func.coalesce(videos.c.n, 0),
        func.coalesce(likes.c.n, 0),
        func.coalesce(dislikes.c.n, 0),
    )
    query: Select[Any] = (
        select(Tag, *counts)
        .outerjoin(videos, videos.c.tag_id == Tag.id)
        .outerjoin(likes, likes.c.tag_id == Tag.id)
        .outerjoin(dislikes, dislikes.c.tag_id == Tag.id)
    )
    if scope is not None:
        query = query.where(tag_in_scope_clause(scope))
    if q.strip():
        query = query.where(Tag.name.ilike(f"%{q.strip().lower()}%"))
    if hidden is not None:
        query = query.where(Tag.is_hidden.is_(hidden))
    total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
    columns = {"videos": counts[0], "likes": counts[1], "dislikes": counts[2], "name": Tag.name}
    order = [_order(columns[sort], descending)]
    if sort != "name":
        order.append(Tag.name.asc())
    offset, limit = _page(offset, limit)
    rows = db.execute(query.order_by(*order).offset(offset).limit(limit))
    return total, [TagRow(t, int(v), int(lk), int(dl)) for t, v, lk, dl in rows]


def tag_in_scope_clause(scope: Rule) -> ColumnElement[bool]:
    """The tag is on a video or recipe from a source in this scope."""
    on_videos = (
        select(video_tags.c.tag_id)
        .join(Video, Video.id == video_tags.c.video_id)
        .where(scope.clause(Video.source_id))
    )
    on_recipes = (
        select(recipe_tags.c.tag_id)
        .join(Recipe, Recipe.id == recipe_tags.c.recipe_id)
        .where(scope.clause(Recipe.source_id))
    )
    return Tag.id.in_(on_videos) | Tag.id.in_(on_recipes)


def tag_in_scope(db: Session, scope: Rule | None, tag_id: int) -> bool:
    if scope is None:
        return True
    return db.scalar(select(Tag.id).where(Tag.id == tag_id, tag_in_scope_clause(scope))) is not None


def tag_row(db: Session, tag: Tag, scope: Rule | None = None) -> TagRow:
    videos = (
        db.scalar(
            select(func.count())
            .select_from(video_tags)
            .join(Video, Video.id == video_tags.c.video_id)
            .where(video_tags.c.tag_id == tag.id, _in_scope(scope, Video.source_id))
        )
        or 0
    )
    counts = dict(
        db.execute(
            select(Verdict.value, func.count())
            .join(video_tags, video_tags.c.video_id == Verdict.video_id)
            .join(Video, Video.id == video_tags.c.video_id)
            .where(video_tags.c.tag_id == tag.id, _in_scope(scope, Video.source_id))
            .group_by(Verdict.value)
        ).all()
    )
    return TagRow(tag, int(videos), int(counts.get(LIKE, 0)), int(counts.get(DISLIKE, 0)))


def get_tag(db: Session, tag_id: int) -> Tag:
    tag = db.get(Tag, tag_id)
    if tag is None:
        raise CatalogueNotFoundError
    return tag


def similar_key(name: str) -> str:
    """Names that only differ in spacing, punctuation, accents, case or a plural 's'
    share a key: "Chocolate Cake", "chocolate-cake", "chocolatecakes"."""
    text = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower()
    key = re.sub(r"[^a-z0-9]", "", text)
    if len(key) > 3 and key.endswith("s") and not key.endswith("ss"):
        key = key[:-1]
    return key


def similar_tags(db: Session, scope: Rule | None = None) -> list[list[TagRow]]:
    """Groups of two or more tags with similar names, biggest first, each group's most
    used tag first (the suggested one to keep)."""
    groups: dict[str, list[TagRow]] = defaultdict(list)
    for row in _all_tag_rows(db, scope):
        key = similar_key(row.tag.name)
        if key:
            groups[key].append(row)
    found = [
        sorted(g, key=lambda r: (-r.videos, -r.user_likes, r.tag.name))
        for g in groups.values()
        if len(g) > 1
    ]
    return sorted(found, key=lambda g: (-sum(r.videos for r in g), g[0].tag.name))


def _all_tag_rows(db: Session, scope: Rule | None = None) -> list[TagRow]:
    rows: list[TagRow] = []
    offset = 0
    while True:
        _, page = list_tags(
            db, sort="name", descending=False, offset=offset, limit=MAX_PAGE, scope=scope
        )
        rows.extend(page)
        if len(page) < MAX_PAGE:
            return rows
        offset += MAX_PAGE


def update_tag(
    db: Session, tag: Tag, *, name: str | None = None, is_hidden: bool | None = None
) -> Tag:
    if name is not None:
        clean = normalise_tag(name)
        if not clean:
            raise CatalogueError("The tag name can't be empty.")
        other = db.scalar(select(Tag).where(Tag.name == clean, Tag.id != tag.id))
        if other is not None:
            raise CatalogueConflictError(
                f"There's already a tag called {clean!r}. Merge the two instead."
            )
        rule = db.get(TagAlias, clean)
        if rule is not None and rule.tag_id != tag.id:
            raise CatalogueConflictError(
                f"{clean!r} is merged into {rule.tag.name!r}. Remove that merge rule first."
            )
        if clean != tag.name:
            # Imports with the old name keep getting this tag.
            if rule is not None:
                db.delete(rule)
            _add_alias(db, tag.name, tag.id)
            tag.name = clean
    if is_hidden is not None:
        tag.is_hidden = is_hidden
    db.commit()
    db.expire(tag, ["aliases"])  # rules added by name, not through the collection
    return tag


def _move_user_rows(db: Session, entity_type: str, target_id: int, source_ids: set[int]) -> None:
    """Point mood rules and per-user hides at the target, without duplicates."""
    for model, key in ((MoodRule, MoodRule.mood_id), (HiddenEntity, HiddenEntity.user_id)):
        owners_with_target = set(
            db.scalars(
                select(key).where(model.entity_type == entity_type, model.entity_id == target_id)
            )
        )
        for row in db.scalars(
            select(model).where(model.entity_type == entity_type, model.entity_id.in_(source_ids))
        ).all():
            owner = row.mood_id if model is MoodRule else row.user_id
            if owner in owners_with_target:
                db.delete(row)
            else:
                row.entity_id = target_id
                owners_with_target.add(owner)
    db.flush()


def _forget(db: Session, entity_type: str, ids: Iterable[int]) -> None:
    ids = set(ids)
    for model in (MoodRule, HiddenEntity, Score):
        db.execute(delete(model).where(model.entity_type == entity_type, model.entity_id.in_(ids)))


def _move_recipe_tags(db: Session, target_id: int, source_ids: set[int]) -> None:
    """Recipes with a merged tag get the target tag (keeping why they had it)."""
    have = set(db.scalars(select(recipe_tags.c.recipe_id).where(recipe_tags.c.tag_id == target_id)))
    add: dict[int, str] = {}
    for recipe_id, kind in db.execute(
        select(recipe_tags.c.recipe_id, recipe_tags.c.kind).where(
            recipe_tags.c.tag_id.in_(source_ids)
        )
    ):
        if recipe_id not in have:
            add.setdefault(recipe_id, kind)
    if add:
        db.execute(
            insert(recipe_tags),
            [{"recipe_id": r, "tag_id": target_id, "kind": k} for r, k in add.items()],
        )
    db.execute(delete(recipe_tags).where(recipe_tags.c.tag_id.in_(source_ids)))


def _add_alias(db: Session, name: str, tag_id: int) -> None:
    rule = db.get(TagAlias, name)
    if rule is None:
        db.add(TagAlias(name=name, tag_id=tag_id))
    else:
        rule.tag_id = tag_id
    db.flush()


def merge_tags(db: Session, target: Tag, source_ids: Iterable[int]) -> Tag:
    """Fold other tags into the target: their videos get the target tag, then they go.
    Their names (and names merged into them before) become merge rules for the target,
    so later imports with them get the target tag."""
    ids = {i for i in source_ids if i != target.id}
    if not ids:
        raise CatalogueError("Choose at least one other tag to merge.")
    found = {t.id: t.name for t in db.scalars(select(Tag).where(Tag.id.in_(ids)))}
    if set(found) != ids:
        raise CatalogueNotFoundError
    db.execute(update(TagAlias).where(TagAlias.tag_id.in_(ids)).values(tag_id=target.id))
    for name in found.values():
        _add_alias(db, name, target.id)
    video_ids = set(db.scalars(select(video_tags.c.video_id).where(video_tags.c.tag_id.in_(ids))))
    already = set(db.scalars(select(video_tags.c.video_id).where(video_tags.c.tag_id == target.id)))
    new = sorted(video_ids - already)
    if new:
        db.execute(insert(video_tags), [{"video_id": v, "tag_id": target.id} for v in new])
    _move_recipe_tags(db, target.id, ids)
    db.execute(delete(video_tags).where(video_tags.c.tag_id.in_(ids)))
    _move_user_rows(db, ENTITY_TAG, target.id, ids)
    _forget(db, ENTITY_TAG, ids)
    db.execute(delete(Tag).where(Tag.id.in_(ids)))
    db.expire_all()
    scoring.recompute(db, ENTITY_TAG, [target.id])
    db.commit()
    return target


def delete_tag(db: Session, tag: Tag) -> None:
    """Take the tag off every video and remove it (and users' scores, hides and mood rules)."""
    db.execute(delete(video_tags).where(video_tags.c.tag_id == tag.id))
    _forget(db, ENTITY_TAG, [tag.id])
    db.delete(tag)
    db.commit()
    db.expire_all()


def remove_tag_alias(db: Session, tag: Tag, name: str) -> None:
    """Drop a merge rule: imports with that name make (or use) a tag of their own again."""
    rule = db.get(TagAlias, name)
    if rule is None or rule.tag_id != tag.id:
        raise CatalogueNotFoundError
    db.delete(rule)
    db.commit()
    db.expire(tag, ["aliases"])


# --- creators ----------------------------------------------------------------------------


@dataclass
class CreatorRow:
    creator: Creator
    videos: int
    user_likes: int
    user_dislikes: int
    obsessions: int = 0  # times users picked them in obsession mode, all users together
    follows: int = 0  # Tastebud users following them


CREATOR_SORTS = ("likes", "dislikes", "videos", "obsessions", "follows", "followers", "name")


def _follow_counts() -> Any:
    return (
        select(Follow.creator_id.label("creator_id"), func.count().label("n"))
        .group_by(Follow.creator_id)
        .subquery()
    )


def _obsession_counts() -> Any:
    return (
        select(
            ObsessionCount.creator_id.label("creator_id"),
            func.sum(ObsessionCount.times).label("n"),
        )
        .group_by(ObsessionCount.creator_id)
        .subquery()
    )


def list_creators(
    db: Session,
    *,
    q: str = "",
    source_id: int | None = None,
    sort: str = "likes",
    descending: bool = True,
    hidden: bool | None = None,
    offset: int = 0,
    limit: int = 100,
    scope: Rule | None = None,
) -> tuple[int, list[CreatorRow]]:
    if sort not in CREATOR_SORTS:
        raise CatalogueError(f"Unknown sort {sort!r}.")
    videos, likes, dislikes = _creator_counts()
    obsessions = _obsession_counts()
    followers = _follow_counts()
    counts = (
        func.coalesce(videos.c.n, 0),
        func.coalesce(likes.c.n, 0),
        func.coalesce(dislikes.c.n, 0),
        func.coalesce(obsessions.c.n, 0),
        func.coalesce(followers.c.n, 0),
    )
    query: Select[Any] = (
        select(Creator, *counts)
        .join(Source, Source.id == Creator.source_id)
        .outerjoin(videos, videos.c.creator_id == Creator.id)
        .outerjoin(likes, likes.c.creator_id == Creator.id)
        .outerjoin(dislikes, dislikes.c.creator_id == Creator.id)
        .outerjoin(obsessions, obsessions.c.creator_id == Creator.id)
        .outerjoin(followers, followers.c.creator_id == Creator.id)
    )
    if scope is not None:
        query = query.where(scope.clause(Creator.source_id))
    if q.strip():
        pattern = f"%{q.strip()}%"
        query = query.where(Creator.name.ilike(pattern) | Creator.handle.ilike(pattern))
    if source_id is not None:
        query = query.where(Creator.source_id == source_id)
    if hidden is not None:
        query = query.where(Creator.is_hidden.is_(hidden))
    total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
    columns: dict[str, ColumnElement[Any]] = {
        "videos": counts[0],
        "likes": counts[1],
        "dislikes": counts[2],
        "obsessions": counts[3],
        "follows": counts[4],
        "followers": Creator.follower_count,
        "name": func.lower(Creator.name),
    }
    order = [_order(columns[sort], descending)]
    if sort != "name":
        order.append(func.lower(Creator.name).asc())
    offset, limit = _page(offset, limit)
    rows = db.execute(query.order_by(*order, Creator.id).offset(offset).limit(limit))
    return total, [
        CreatorRow(c, int(v), int(lk), int(dl), int(ob), int(fo)) for c, v, lk, dl, ob, fo in rows
    ]


def creator_row(db: Session, creator: Creator) -> CreatorRow:
    videos, likes, dislikes = (
        db.scalar(select(func.count()).where(Video.creator_id == creator.id)) or 0,
        *_creator_verdicts(db, creator.id),
    )
    obsessions = db.scalar(
        select(func.coalesce(func.sum(ObsessionCount.times), 0)).where(
            ObsessionCount.creator_id == creator.id
        )
    )
    follows = db.scalar(select(func.count()).where(Follow.creator_id == creator.id)) or 0
    return CreatorRow(creator, int(videos), likes, dislikes, int(obsessions or 0), int(follows))


def _creator_verdicts(db: Session, creator_id: int) -> tuple[int, int]:
    counts = dict(
        db.execute(
            select(Verdict.value, func.count())
            .join(Video, Video.id == Verdict.video_id)
            .where(Video.creator_id == creator_id)
            .group_by(Verdict.value)
        ).all()
    )
    return int(counts.get(LIKE, 0)), int(counts.get(DISLIKE, 0))


def get_creator(db: Session, creator_id: int) -> Creator:
    creator = db.get(Creator, creator_id)
    if creator is None:
        raise CatalogueNotFoundError
    return creator


def update_creator(
    db: Session, creator: Creator, *, name: str | None = None, is_hidden: bool | None = None
) -> Creator:
    if name is not None:
        clean = " ".join(name.split())[:255]
        if not clean:
            raise CatalogueError("The name can't be empty.")
        creator.name = clean
    if is_hidden is not None:
        creator.is_hidden = is_hidden
    db.commit()
    return creator


def merge_creators(db: Session, target: Creator, source_ids: Iterable[int]) -> Creator:
    """Fold other creators on the same source into the target: their videos move to it."""
    ids = {i for i in source_ids if i != target.id}
    if not ids:
        raise CatalogueError("Choose at least one other creator to merge.")
    sources = dict(
        db.execute(select(Creator.id, Creator.source_id).where(Creator.id.in_(ids))).tuples().all()
    )
    if set(sources) != ids:
        raise CatalogueNotFoundError
    if any(s != target.source_id for s in sources.values()):
        raise CatalogueError("Only creators on the same source can be merged.")
    if not target.avatar_path:
        target.avatar_path = db.scalar(
            select(Creator.avatar_path)
            .where(Creator.id.in_(ids), Creator.avatar_path.is_not(None))
            .limit(1)
        )
    db.execute(update(Video).where(Video.creator_id.in_(ids)).values(creator_id=target.id))
    db.execute(update(Recipe).where(Recipe.creator_id.in_(ids)).values(creator_id=target.id))
    _move_user_rows(db, ENTITY_CREATOR, target.id, ids)
    from app.services import experiments, follows  # here: avoids an import cycle

    experiments.merge_creators(db, target.id, ids)
    follows.merge_creators(db, target.id, ids)
    _forget(db, ENTITY_CREATOR, ids)
    db.execute(delete(Creator).where(Creator.id.in_(ids)))
    db.expire_all()
    scoring.recompute(db, ENTITY_CREATOR, [target.id])
    db.commit()
    return target
