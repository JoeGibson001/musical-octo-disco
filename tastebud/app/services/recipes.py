"""Recipes (CLAUDE.md section 17): registering them from the importer, the card feed,
verdicts and the admin list.

The card feed works like the video feed: the main feed shows recipes the viewer
hasn't judged yet, most popular on their site first with a slight lean towards
their taste (guests get popularity only, their seen list lives in the browser).
Filtered feeds (creator, tag, source, collection, mood, disliked, history) show
judged recipes too.
"""

from __future__ import annotations

import json
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

from sqlalchemy import (
    ColumnElement,
    Select,
    and_,
    case,
    delete,
    func,
    insert,
    or_,
    select,
)
from sqlalchemy.orm import Session, aliased

from app.config import Settings
from app.db import utcnow
from app.models import (
    DISLIKE,
    ENTITY_CREATOR,
    ENTITY_TAG,
    LIKE,
    RECIPE_READY,
    RECIPE_STATUSES,
    TAG_CATEGORY,
    TAG_COURSE,
    TAG_CUISINE,
    TAG_INGREDIENT,
    VERDICT_VALUES,
    Creator,
    HiddenEntity,
    Mood,
    Recipe,
    RecipeCollectionItem,
    RecipeVerdict,
    Source,
    Tag,
    User,
    recipe_tags,
)
from app.schemas.recipes import RecipeIn, RecipeMetricsIn, RecipeMetricsItemIn
from app.services import collections, links, moods, ranking, scoring, visibility
from app.services.feed import (
    CANDIDATES,
    LINK_KINDS,
    MAX_PAGE_SIZE,
    MORE,
    PAGE_SIZE,
    PERSONAL_KINDS,
    SEARCH,
    FeedFilter,
    FeedNotFoundError,
    FeedView,
    decode_cursor,
    view_order,
)
from app.services.media import normalise_tag, safe_media_path, tags_by_name
from app.services.sources import get_source_by_platform, source_for_url

SOURCE_KIND_VIDEO = "video"
SOURCE_KIND_RECIPE = "recipe"
SOURCE_KINDS = (SOURCE_KIND_VIDEO, SOURCE_KIND_RECIPE)

# When one tag comes from more than one place, the first kind here wins (course and
# cuisine matter most: a dislike counts lightly against them).
_KIND_ORDER = (TAG_COURSE, TAG_CUISINE, TAG_INGREDIENT, TAG_CATEGORY)


class RecipeError(ValueError):
    """Bad input. The message is safe to return."""


# --- from the importer -------------------------------------------------------------------


def ensure_recipe_source(db: Session, platform: str, url: str) -> Source:
    """The recipe site's source: by platform, then by host, else a new recipe source."""
    source = get_source_by_platform(db, platform) or source_for_url(db, url)
    if source is not None:
        return source
    parts = urlsplit(url)
    base_url = f"{parts.scheme}://{parts.netloc}" if parts.scheme and parts.netloc else ""
    name = platform.replace("_", " ").title()
    if db.scalar(select(Source.id).where(Source.name == name)) is not None:
        name = f"{name} ({platform})"
    source = Source(
        name=name[:64],
        platform=platform,
        base_url=base_url,
        is_enabled=True,
        kind=SOURCE_KIND_RECIPE,
    )
    db.add(source)
    db.flush()
    return source


def _author(db: Session, source: Source, name: str) -> Creator:
    clean = " ".join(name.split())[:255]
    creator = db.scalar(
        select(Creator).where(Creator.source_id == source.id, Creator.name == clean).limit(1)
    )
    if creator is None:
        creator = Creator(source_id=source.id, name=clean)
        db.add(creator)
        db.flush()
    return creator


def tag_names(data: RecipeIn) -> list[tuple[str, str]]:
    """(tag name, kind) from the recipe's courses, cuisines, ingredients and categories."""
    by_kind = {
        TAG_COURSE: data.courses,
        TAG_CUISINE: data.cuisines,
        TAG_INGREDIENT: data.ingredient_tags,
        TAG_CATEGORY: data.categories,
    }
    seen: dict[str, str] = {}
    for kind in _KIND_ORDER:
        for raw in by_kind[kind]:
            name = normalise_tag(raw)
            if name and name not in seen:
                seen[name] = kind
    return list(seen.items())


def _set_tags(db: Session, recipe: Recipe, names: list[tuple[str, str]]) -> set[int]:
    """Replace the recipe's tags. Returns the tag ids before and after (for rescoring)."""
    before = set(
        db.scalars(select(recipe_tags.c.tag_id).where(recipe_tags.c.recipe_id == recipe.id))
    )
    found = tags_by_name(db, [name for name, _ in names])
    db.flush()
    # Merge rules can point several names at one tag: it keeps the first name's kind.
    kinds: dict[int, str] = {}
    for name, kind in names:
        kinds.setdefault(found[name].id, kind)
    db.execute(delete(recipe_tags).where(recipe_tags.c.recipe_id == recipe.id))
    if kinds:
        db.execute(
            insert(recipe_tags),
            [
                {"recipe_id": recipe.id, "tag_id": tag_id, "kind": kind}
                for tag_id, kind in kinds.items()
            ],
        )
    after = set(kinds)
    db.expire(recipe, ["tags"])
    return before ^ after


def apply_metrics(recipe: Recipe, metrics: RecipeMetricsIn) -> bool:
    """Copy a reading onto the recipe if it is the newest."""
    if metrics.is_empty():
        return False
    fetched_at = metrics.fetched_at or utcnow()
    if recipe.metrics_fetched_at is None or fetched_at >= recipe.metrics_fetched_at:
        for field in ("rating_value", "rating_count", "comment_count"):
            value = getattr(metrics, field)
            if value is not None:
                setattr(recipe, field, value)
        recipe.metrics_fetched_at = fetched_at
    return True


def register_recipe(db: Session, data: RecipeIn) -> tuple[Recipe, bool]:
    """Create or update a recipe from the importer. Idempotent on platform + external_id."""
    thumb_path = safe_media_path(data.thumb_path)
    metadata_path = safe_media_path(data.metadata_path)
    source = ensure_recipe_source(db, data.platform, data.original_url)
    creator = _author(db, source, data.creator.name) if data.creator else None

    recipe = db.scalar(
        select(Recipe).where(
            Recipe.platform == data.platform, Recipe.external_id == data.external_id
        )
    )
    created = recipe is None
    if recipe is None:
        recipe = Recipe(platform=data.platform, external_id=data.external_id, imported_at=utcnow())
        db.add(recipe)
    old_creator = recipe.creator_id
    recipe.source_id = source.id
    recipe.creator_id = creator.id if creator else recipe.creator_id
    recipe.title = data.title or data.external_id
    recipe.description = data.description
    recipe.original_url = data.original_url
    recipe.thumb_path = thumb_path or recipe.thumb_path
    recipe.metadata_path = metadata_path
    recipe.ingredients = json.dumps(data.ingredients, ensure_ascii=False)
    recipe.prep_min = data.prep_min
    recipe.cook_min = data.cook_min
    recipe.total_min = data.total_min
    recipe.servings = data.servings
    recipe.published_at = data.published_at
    if created:
        recipe.status = RECIPE_READY
    db.flush()
    changed_tags = _set_tags(db, recipe, tag_names(data))
    if data.metrics is not None:
        apply_metrics(recipe, data.metrics)
    if not created:
        # Users may have judged it already: their scores follow the new tags and author.
        scoring.recompute(db, ENTITY_TAG, changed_tags)
        if old_creator != recipe.creator_id:
            scoring.recompute(db, ENTITY_CREATOR, [old_creator, recipe.creator_id])  # type: ignore[list-item]
    db.commit()
    ranking.recompute_recipe_popularity(db, [source.id])
    return recipe, created


def update_metrics(db: Session, items: list[RecipeMetricsItemIn]) -> tuple[int, list[str]]:
    """Fresh ratings and comment counts. Returns (updated, 'platform:id' keys not found)."""
    updated = 0
    missing: list[str] = []
    sources: set[int] = set()
    for item in items:
        recipe = db.scalar(
            select(Recipe).where(
                Recipe.platform == item.platform, Recipe.external_id == item.external_id
            )
        )
        if recipe is None:
            missing.append(f"{item.platform}:{item.external_id}")
            continue
        if apply_metrics(recipe, item):
            updated += 1
            sources.add(recipe.source_id)
    db.commit()
    ranking.recompute_recipe_popularity(db, sources)
    return updated, missing


# --- what a viewer can see ---------------------------------------------------------------


def visible_recipes(rule: visibility.Rule) -> Select[tuple[Recipe]]:
    """Ready recipes from visible sources, without hidden creators or tags."""
    return select(Recipe).where(
        Recipe.status == RECIPE_READY,
        rule.clause(Recipe.source_id),
        or_(Recipe.creator_id.is_(None), ~Recipe.creator.has(Creator.is_hidden.is_(True))),
        ~Recipe.tags.any(Tag.is_hidden.is_(True)),
    )


def viewable_recipe(db: Session, user: User | None, recipe_id: int) -> Recipe | None:
    """The recipe if this viewer may open it (card, thumbnail), else None. Super admins: any."""
    recipe = db.get(Recipe, recipe_id)
    if recipe is None:
        return None
    if user is not None and user.is_admin:
        # Admins open hidden ones too; limited admins only on their own sources.
        if user.is_super_admin or visibility.rule_for(db, user).allows(recipe.source_id):
            return recipe
        return None
    if recipe.status != RECIPE_READY:
        return None
    if not visibility.rule_for(db, user).allows(recipe.source_id):
        return None
    return recipe


def not_hidden_by(user_id: int) -> ColumnElement[bool]:
    """The recipe's author and tags aren't hidden by this user (Taste screen)."""
    creators = select(HiddenEntity.entity_id).where(
        HiddenEntity.user_id == user_id, HiddenEntity.entity_type == ENTITY_CREATOR
    )
    tags = select(HiddenEntity.entity_id).where(
        HiddenEntity.user_id == user_id, HiddenEntity.entity_type == ENTITY_TAG
    )
    return and_(
        or_(Recipe.creator_id.is_(None), Recipe.creator_id.not_in(creators)),
        ~Recipe.tags.any(Tag.id.in_(tags)),
    )


def mood_clause(mood: Mood) -> ColumnElement[bool]:
    """The recipe is in this mood: its author or any tag is one of the mood's rules (or,
    for an exclusionary mood, none of them)."""
    return moods.clause(mood, Recipe)


def judged_ids(user_id: int) -> Select[tuple[int]]:
    return select(RecipeVerdict.recipe_id).where(RecipeVerdict.user_id == user_id)


def tag_kinds(db: Session, recipe_ids: Iterable[int]) -> dict[int, dict[int, str]]:
    """recipe id -> {tag id: kind}."""
    ids = list(recipe_ids)
    result: dict[int, dict[int, str]] = {rid: {} for rid in ids}
    if not ids:
        return result
    for recipe_id, tag_id, kind in db.execute(
        select(recipe_tags.c.recipe_id, recipe_tags.c.tag_id, recipe_tags.c.kind).where(
            recipe_tags.c.recipe_id.in_(ids)
        )
    ):
        result[recipe_id][tag_id] = kind
    return result


@dataclass
class Category:
    """A tag offered in the recipe feed's category picker."""

    id: int
    name: str
    kind: str
    count: int


CATEGORY_KINDS = (TAG_COURSE, TAG_CUISINE, TAG_CATEGORY, TAG_INGREDIENT)


def categories(db: Session, user: User | None, rule: visibility.Rule) -> list[Category]:
    """Every course, cuisine, site category and ingredient tag with the number of recipes
    the viewer would get by picking it: for a user, the ones they haven't judged yet (so
    the count matches the feed); for a guest, all visible ones. Biggest first."""
    query = visible_recipes(rule)
    if user is not None:
        query = query.where(Recipe.id.not_in(judged_ids(user.id)), not_hidden_by(user.id))
    ids = query.with_only_columns(Recipe.id)
    count = func.count(func.distinct(recipe_tags.c.recipe_id))
    rows = db.execute(
        select(Tag.id, Tag.name, recipe_tags.c.kind, count)
        .join(recipe_tags, recipe_tags.c.tag_id == Tag.id)
        .where(
            recipe_tags.c.recipe_id.in_(ids),
            recipe_tags.c.kind.in_(CATEGORY_KINDS),
            Tag.is_hidden.is_(False),
        )
        .group_by(Tag.id, Tag.name, recipe_tags.c.kind)
        .order_by(count.desc(), Tag.name)
    )
    return [Category(id=i, name=n, kind=k, count=c) for i, n, k, c in rows]


_POPULAR_FIRST = (Recipe.popularity.desc().nulls_last(), Recipe.id.desc())


def main_feed(
    db: Session,
    user: User | None,
    rule: visibility.Rule,
    settings: Settings,
    exclude: set[int] | None = None,
    limit: int = PAGE_SIZE,
    category: int | None = None,
) -> tuple[list[Recipe], str | None]:
    """Unjudged recipes, popular first with the taste lean. category: only recipes with
    this tag (the category picker)."""
    limit = max(1, min(limit, MAX_PAGE_SIZE))
    query = visible_recipes(rule)
    if category is not None:
        query = query.where(Recipe.tags.any(Tag.id == category))
    if exclude:
        query = query.where(Recipe.id.not_in(exclude))
    if user is None:
        rows = list(db.scalars(query.order_by(*_POPULAR_FIRST).limit(limit + 1)))
        return rows[:limit], MORE if len(rows) > limit else None

    query = query.where(Recipe.id.not_in(judged_ids(user.id)), not_hidden_by(user.id))
    candidates = list(db.scalars(query.order_by(*_POPULAR_FIRST).limit(CANDIDATES)))
    if not candidates:
        return [], None
    taste = scoring.load_taste(db, user.id)
    kinds = tag_kinds(db, [r.id for r in candidates])

    def score(recipe: Recipe) -> float:
        pref = taste.video_preference(recipe.creator_id, kinds[recipe.id])
        return ranking.rank(recipe.popularity, pref, settings.preference_weight)

    ranked = sorted(candidates, key=lambda r: (-score(r), r.id))
    return ranked[:limit], MORE if len(candidates) > limit else None


def filtered_feed(
    db: Session,
    user: User | None,
    rule: visibility.Rule,
    flt: FeedFilter,
    cursor: str | None = None,
    limit: int = PAGE_SIZE,
    view: FeedView | None = None,
    exclude: set[int] | None = None,
) -> tuple[list[Recipe], str | None]:
    """view (collections and moods): its sort, and with new_only just unjudged recipes,
    paged by exclusion (next_cursor MORE)."""
    offset = decode_cursor(cursor)
    limit = max(1, min(limit, MAX_PAGE_SIZE))
    if flt.kind in PERSONAL_KINDS and user is None:
        raise FeedNotFoundError
    query = visible_recipes(rule)
    order: tuple[Any, ...] = _POPULAR_FIRST
    if view is not None:
        order = view_order(view, Recipe.id, Recipe.popularity, Recipe.published_at)
    if flt.kind == "creator":
        query = query.where(Recipe.creator_id == flt.id)
    elif flt.kind == "tag":
        query = query.where(Recipe.tags.any(Tag.id == flt.id))
    elif flt.kind == "source":
        query = query.where(Recipe.source_id == flt.id)
    elif flt.kind == SEARCH:
        if flt.id:
            query = query.where(Recipe.creator_id == flt.id)
        for tag_id in flt.tags:
            query = query.where(Recipe.tags.any(Tag.id == tag_id))
    elif flt.kind == "collection":
        assert user is not None
        try:
            collection = collections.get_owned(db, user.id, flt.id)
        except collections.CollectionNotFoundError:
            raise FeedNotFoundError from None
        query = query.join(RecipeCollectionItem, RecipeCollectionItem.recipe_id == Recipe.id).where(
            RecipeCollectionItem.collection_id == collection.id
        )
        if view is None:
            order = (RecipeCollectionItem.added_at.desc(), Recipe.id.desc())
        else:
            order = view_order(
                view,
                Recipe.id,
                Recipe.popularity,
                Recipe.published_at,
                RecipeCollectionItem.added_at,
            )
    elif flt.kind == "mood":
        assert user is not None
        try:
            mood = moods.get_owned(db, user.id, flt.id)
        except moods.MoodNotFoundError:
            raise FeedNotFoundError from None
        query = query.where(mood_clause(mood), not_hidden_by(user.id))
    elif flt.kind in LINK_KINDS:
        assert user is not None
        try:
            links.get_partner(db, user.id, flt.id)
        except links.LinkNotFoundError:
            raise FeedNotFoundError from None
        theirs = aliased(RecipeVerdict)
        query = query.join(
            theirs,
            and_(theirs.recipe_id == Recipe.id, theirs.user_id == flt.id, theirs.value == LIKE),
        )
        if flt.kind == "match":
            mine = aliased(RecipeVerdict)
            query = query.join(
                mine,
                and_(mine.recipe_id == Recipe.id, mine.user_id == user.id, mine.value == LIKE),
            )
            # Newest match first: when the second of you liked it.
            order = (func.max(mine.updated_at, theirs.updated_at).desc(), Recipe.id.desc())
        else:
            # Theirs to try: recipes they like that you haven't judged, their latest
            # likes first. Judging one takes it out, so it pages by exclusion.
            query = query.where(Recipe.id.not_in(judged_ids(user.id)), not_hidden_by(user.id))
            if exclude:
                query = query.where(Recipe.id.not_in(exclude))
            order = (theirs.updated_at.desc(), Recipe.id.desc())
            rows = list(db.scalars(query.order_by(*order).limit(limit + 1)))
            return rows[:limit], MORE if len(rows) > limit else None
    else:  # disliked, history (every judged recipe)
        assert user is not None
        query = query.join(RecipeVerdict, RecipeVerdict.recipe_id == Recipe.id).where(
            RecipeVerdict.user_id == user.id
        )
        if flt.kind == "disliked":
            query = query.where(RecipeVerdict.value == DISLIKE)
        order = (RecipeVerdict.updated_at.desc(), Recipe.id.desc())
    if view is not None and view.new_only:
        # Guests (search only): what they've seen is in the browser, sent as exclude.
        if user is not None:
            query = query.where(Recipe.id.not_in(judged_ids(user.id)))
        if exclude:
            query = query.where(Recipe.id.not_in(exclude))
        rows = list(db.scalars(query.order_by(*order).limit(limit + 1)))
        return rows[:limit], MORE if len(rows) > limit else None
    rows = list(db.scalars(query.order_by(*order).offset(offset).limit(limit + 1)))
    next_cursor = str(offset + limit) if len(rows) > limit else None
    return rows[:limit], next_cursor


# --- verdicts ----------------------------------------------------------------------------


def verdicts_for(db: Session, user_id: int, recipe_ids: list[int]) -> dict[int, str]:
    if not recipe_ids:
        return {}
    rows = db.execute(
        select(RecipeVerdict.recipe_id, RecipeVerdict.value).where(
            RecipeVerdict.user_id == user_id, RecipeVerdict.recipe_id.in_(recipe_ids)
        )
    )
    return {recipe_id: value for recipe_id, value in rows}


def _sync_liked(db: Session, user_id: int, recipe_id: int, *, liked: bool) -> None:
    liked_collection = collections.liked_collection(db, user_id)
    if liked:
        collections.add_recipe(db, liked_collection, recipe_id)
    else:
        collections.remove_recipe(db, liked_collection, recipe_id)


def set_verdict(db: Session, user: User, recipe: Recipe, value: str) -> str | None:
    """Like or dislike. Returns the previous verdict (for undo)."""
    if value not in VERDICT_VALUES:
        raise RecipeError(f"Unknown verdict {value!r}.")
    row = db.get(RecipeVerdict, (user.id, recipe.id))
    old = row.value if row else None
    if old == value:
        return old
    if row is None:
        db.add(RecipeVerdict(user_id=user.id, recipe_id=recipe.id, value=value))
    else:
        row.value = value
        row.updated_at = utcnow()
    scoring.change_recipe_verdict(db, user.id, recipe, old, value)
    _sync_liked(db, user.id, recipe.id, liked=value == LIKE)
    db.commit()
    return old


def clear_verdict(db: Session, user: User, recipe: Recipe) -> str | None:
    """Remove the verdict (undo). Returns what it was."""
    row = db.get(RecipeVerdict, (user.id, recipe.id))
    if row is None:
        return None
    old = row.value
    db.delete(row)
    scoring.change_recipe_verdict(db, user.id, recipe, old, None)
    _sync_liked(db, user.id, recipe.id, liked=False)
    db.commit()
    return old


# --- linked accounts ---------------------------------------------------------------------


def liked_by(user_id: int) -> Select[tuple[int]]:
    return select(RecipeVerdict.recipe_id).where(
        RecipeVerdict.user_id == user_id, RecipeVerdict.value == LIKE
    )


@dataclass
class LinkStats:
    """How two linked users' recipe likes compare (recipes the viewer can see only)."""

    you_like: int
    they_like: int
    both_like: int
    to_try: int  # they like it and you haven't judged it yet


def link_stats(db: Session, user: User, partner_id: int, rule: visibility.Rule) -> LinkStats:
    ids = visible_recipes(rule).with_only_columns(Recipe.id)

    def count(*where: ColumnElement[bool]) -> int:
        return (
            db.scalar(select(func.count()).where(Recipe.id.in_(ids), *where).select_from(Recipe))
            or 0
        )

    mine = Recipe.id.in_(liked_by(user.id))
    theirs = Recipe.id.in_(liked_by(partner_id))
    return LinkStats(
        you_like=count(mine),
        they_like=count(theirs),
        both_like=count(mine, theirs),
        to_try=count(theirs, Recipe.id.not_in(judged_ids(user.id)), not_hidden_by(user.id)),
    )


MAX_NEW_MATCHES = 20


def new_matches(
    db: Session, user: User, rule: visibility.Rule
) -> tuple[list[tuple[Recipe, User]], int]:
    """Matches you haven't been shown: recipes you liked that a linked account liked
    after you (you saw the match live if you liked second), since you last looked.
    Returns (the newest MAX_NEW_MATCHES as (recipe, them), how many in all)."""
    found: list[tuple[Recipe, User, Any]] = []
    total = 0
    for link, partner in links.linked(db, user.id):
        mine = aliased(RecipeVerdict)
        theirs = aliased(RecipeVerdict)
        query = (
            visible_recipes(rule)
            .join(mine, and_(mine.recipe_id == Recipe.id, mine.user_id == user.id))
            .join(theirs, and_(theirs.recipe_id == Recipe.id, theirs.user_id == partner.id))
            .where(
                mine.value == LIKE,
                theirs.value == LIKE,
                theirs.updated_at > mine.updated_at,
                theirs.updated_at > links.seen_at(link, user.id),
            )
        )
        total += db.scalar(query.with_only_columns(func.count(Recipe.id))) or 0
        rows = db.execute(
            query.add_columns(theirs.updated_at)
            .order_by(theirs.updated_at.desc())
            .limit(MAX_NEW_MATCHES)
        )
        found.extend((recipe, partner, when) for recipe, when in rows)
    found.sort(key=lambda row: row[2], reverse=True)
    return [(recipe, partner) for recipe, partner, _ in found[:MAX_NEW_MATCHES]], total


# --- admin -------------------------------------------------------------------------------


@dataclass
class RecipeRow:
    recipe: Recipe
    user_likes: int
    user_dislikes: int


RECIPE_SORTS = ("imported", "popularity", "rating", "likes", "dislikes", "title")


def list_recipes(
    db: Session,
    *,
    q: str = "",
    status: str | None = None,
    source_id: int | None = None,
    sort: str = "imported",
    descending: bool = True,
    offset: int = 0,
    limit: int = 50,
    scope: visibility.Rule | None = None,
) -> tuple[list[RecipeRow], int]:
    likes = (
        select(func.count())
        .where(RecipeVerdict.recipe_id == Recipe.id, RecipeVerdict.value == LIKE)
        .scalar_subquery()
    )
    dislikes = (
        select(func.count())
        .where(RecipeVerdict.recipe_id == Recipe.id, RecipeVerdict.value == DISLIKE)
        .scalar_subquery()
    )
    query = select(Recipe, likes, dislikes)
    count = select(func.count(Recipe.id))
    conditions: list[ColumnElement[bool]] = []
    needle = q.strip().lower()
    if needle:
        conditions.append(func.lower(Recipe.title).contains(needle, autoescape=True))
    if status in RECIPE_STATUSES:
        conditions.append(Recipe.status == status)
    if source_id is not None:
        conditions.append(Recipe.source_id == source_id)
    if scope is not None:
        conditions.append(scope.clause(Recipe.source_id))
    if conditions:
        query = query.where(*conditions)
        count = count.where(*conditions)
    column = {
        "imported": Recipe.imported_at,
        "popularity": Recipe.popularity,
        "rating": Recipe.rating_value,
        "likes": likes,
        "dislikes": dislikes,
        "title": func.lower(Recipe.title),
    }.get(sort, Recipe.imported_at)
    ordered = column.desc().nulls_last() if descending else column.asc().nulls_last()
    query = query.order_by(ordered, Recipe.id.desc()).offset(max(offset, 0))
    rows = db.execute(query.limit(max(1, min(limit, 200))))
    total = db.scalar(count) or 0
    return [RecipeRow(recipe, int(lk or 0), int(dk or 0)) for recipe, lk, dk in rows], total


def user_counts(db: Session, recipe_id: int) -> tuple[int, int]:
    row = db.execute(
        select(
            func.sum(case((RecipeVerdict.value == LIKE, 1), else_=0)),
            func.sum(case((RecipeVerdict.value == DISLIKE, 1), else_=0)),
        ).where(RecipeVerdict.recipe_id == recipe_id)
    ).one()
    return int(row[0] or 0), int(row[1] or 0)


def update_recipe(
    db: Session, recipe: Recipe, *, status: str | None = None, title: str | None = None
) -> Recipe:
    if status is not None:
        if status not in RECIPE_STATUSES:
            raise RecipeError("Unknown status.")
        recipe.status = status
    if title is not None:
        clean = " ".join(title.split())
        if not clean:
            raise RecipeError("Enter a title.")
        recipe.title = clean[:1024]
    db.commit()
    return recipe


def delete_recipe(db: Session, recipe: Recipe) -> None:
    """Remove the recipe and everything pointing at it; users' scores are rebuilt."""
    tag_ids = set(
        db.scalars(select(recipe_tags.c.tag_id).where(recipe_tags.c.recipe_id == recipe.id))
    )
    creator_id = recipe.creator_id
    source_id = recipe.source_id
    db.delete(recipe)
    db.flush()
    scoring.recompute(db, ENTITY_TAG, tag_ids)
    if creator_id is not None:
        scoring.recompute(db, ENTITY_CREATOR, [creator_id])
    db.commit()
    ranking.recompute_recipe_popularity(db, [source_id])
