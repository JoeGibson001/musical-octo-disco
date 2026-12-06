"""Collections: hand-made lists of videos. Every user has two built-in ones:

- Liked: every like is added automatically, and removing the like removes it.
  It can't be edited by hand, renamed or deleted.
- Favourites: hand-picked; can't be renamed or deleted.

Custom collections can be created, renamed, reordered and deleted.
"""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models import (
    COLLECTION_CUSTOM,
    COLLECTION_FAVOURITES,
    COLLECTION_LIKED,
    RECIPE_READY,
    VIDEO_READY,
    Collection,
    CollectionItem,
    Recipe,
    RecipeCollectionItem,
    Video,
)
from app.services import visibility

BUILTINS = ((COLLECTION_LIKED, "Liked"), (COLLECTION_FAVOURITES, "Favourites"))
MAX_NAME = 100
MAX_COLLECTIONS = 200


class CollectionError(ValueError):
    pass


class CollectionNotFoundError(LookupError):
    pass


def ensure_builtin(db: Session, user_id: int) -> dict[str, Collection]:
    """Create Liked and Favourites if missing. No commit."""
    existing = {
        c.kind: c
        for c in db.scalars(
            select(Collection).where(
                Collection.user_id == user_id,
                Collection.kind.in_([kind for kind, _ in BUILTINS]),
            )
        )
    }
    for order, (kind, name) in enumerate(BUILTINS):
        if kind not in existing:
            collection = Collection(user_id=user_id, name=name, kind=kind, sort_order=order)
            db.add(collection)
            existing[kind] = collection
    db.flush()
    return existing


def liked_collection(db: Session, user_id: int) -> Collection:
    return ensure_builtin(db, user_id)[COLLECTION_LIKED]


def favourites_collection(db: Session, user_id: int) -> Collection:
    return ensure_builtin(db, user_id)[COLLECTION_FAVOURITES]


def favourite_ids(db: Session, user_id: int, video_ids: list[int]) -> set[int]:
    """Which of these videos are in the user's Favourites."""
    if not video_ids:
        return set()
    query = (
        select(CollectionItem.video_id)
        .join(Collection, Collection.id == CollectionItem.collection_id)
        .where(
            Collection.user_id == user_id,
            Collection.kind == COLLECTION_FAVOURITES,
            CollectionItem.video_id.in_(video_ids),
        )
    )
    return set(db.scalars(query))


def set_favourite(db: Session, user_id: int, video_id: int, on: bool) -> None:
    """Add a video to Favourites or take it out (the heart in the player)."""
    favourites = favourites_collection(db, user_id)
    if on:
        add_item(db, favourites, video_id)
    else:
        remove_item(db, favourites, video_id)
    db.commit()


def add_item(db: Session, collection: Collection, video_id: int) -> bool:
    """Add a video (no-op if it's there). No commit. True if added."""
    if db.get(CollectionItem, (collection.id, video_id)) is not None:
        return False
    db.add(CollectionItem(collection_id=collection.id, video_id=video_id))
    db.flush()
    return True


def remove_item(db: Session, collection: Collection, video_id: int) -> None:
    db.execute(
        delete(CollectionItem).where(
            CollectionItem.collection_id == collection.id, CollectionItem.video_id == video_id
        )
    )


# --- recipes (Liked, Favourites and custom collections hold both kinds) ---------------


def add_recipe(db: Session, collection: Collection, recipe_id: int) -> bool:
    """Add a recipe (no-op if it's there). No commit. True if added."""
    if db.get(RecipeCollectionItem, (collection.id, recipe_id)) is not None:
        return False
    db.add(RecipeCollectionItem(collection_id=collection.id, recipe_id=recipe_id))
    db.flush()
    return True


def remove_recipe(db: Session, collection: Collection, recipe_id: int) -> None:
    db.execute(
        delete(RecipeCollectionItem).where(
            RecipeCollectionItem.collection_id == collection.id,
            RecipeCollectionItem.recipe_id == recipe_id,
        )
    )


def favourite_recipe_ids(db: Session, user_id: int, recipe_ids: list[int]) -> set[int]:
    if not recipe_ids:
        return set()
    query = (
        select(RecipeCollectionItem.recipe_id)
        .join(Collection, Collection.id == RecipeCollectionItem.collection_id)
        .where(
            Collection.user_id == user_id,
            Collection.kind == COLLECTION_FAVOURITES,
            RecipeCollectionItem.recipe_id.in_(recipe_ids),
        )
    )
    return set(db.scalars(query))


def set_recipe_favourite(db: Session, user_id: int, recipe_id: int, on: bool) -> None:
    favourites = favourites_collection(db, user_id)
    if on:
        add_recipe(db, favourites, recipe_id)
    else:
        remove_recipe(db, favourites, recipe_id)
    db.commit()


def add_recipe_by_hand(db: Session, collection: Collection, recipe_id: int) -> bool:
    if collection.kind == COLLECTION_LIKED:
        raise CollectionError("Like a recipe to add it to Liked.")
    added = add_recipe(db, collection, recipe_id)
    db.commit()
    return added


def remove_recipe_by_hand(db: Session, collection: Collection, recipe_id: int) -> None:
    if collection.kind == COLLECTION_LIKED:
        raise CollectionError("Remove the like to take a recipe out of Liked.")
    remove_recipe(db, collection, recipe_id)
    db.commit()


# --- for the API ---------------------------------------------------------------------


@dataclass(frozen=True)
class CollectionSummary:
    collection: Collection
    count: int
    cover_video_id: int | None
    contains: bool | None
    recipe_count: int = 0
    cover_recipe_id: int | None = None


def get_owned(db: Session, user_id: int, collection_id: int) -> Collection:
    collection = db.get(Collection, collection_id)
    if collection is None or collection.user_id != user_id:
        raise CollectionNotFoundError
    return collection


def list_collections(
    db: Session,
    user_id: int,
    rule: visibility.Rule,
    video_id: int | None = None,
    recipe_id: int | None = None,
) -> list[CollectionSummary]:
    """The user's collections in order, with counts and a cover (visible items only).

    With video_id or recipe_id, each says whether it holds that video or recipe.
    """
    ensure_builtin(db, user_id)
    db.commit()
    rows = list(
        db.scalars(
            select(Collection)
            .where(Collection.user_id == user_id)
            .order_by(Collection.sort_order, Collection.id)
        )
    )
    containing: set[int] = set()
    if video_id is not None:
        containing = set(
            db.scalars(
                select(CollectionItem.collection_id)
                .join(Collection, Collection.id == CollectionItem.collection_id)
                .where(Collection.user_id == user_id, CollectionItem.video_id == video_id)
            )
        )
    elif recipe_id is not None:
        containing = set(
            db.scalars(
                select(RecipeCollectionItem.collection_id)
                .join(Collection, Collection.id == RecipeCollectionItem.collection_id)
                .where(Collection.user_id == user_id, RecipeCollectionItem.recipe_id == recipe_id)
            )
        )
    asked = video_id is not None or recipe_id is not None
    result = []
    for collection in rows:
        visible = (
            select(CollectionItem.video_id)
            .join(Video, Video.id == CollectionItem.video_id)
            .where(
                CollectionItem.collection_id == collection.id,
                Video.status == VIDEO_READY,
                rule.clause(Video.source_id),
            )
        )
        count = db.scalar(select(func.count()).select_from(visible.subquery())) or 0
        cover = db.scalar(visible.order_by(CollectionItem.added_at.desc()).limit(1))
        visible_recipes = (
            select(RecipeCollectionItem.recipe_id)
            .join(Recipe, Recipe.id == RecipeCollectionItem.recipe_id)
            .where(
                RecipeCollectionItem.collection_id == collection.id,
                Recipe.status == RECIPE_READY,
                rule.clause(Recipe.source_id),
            )
        )
        recipe_count = db.scalar(select(func.count()).select_from(visible_recipes.subquery())) or 0
        recipe_cover = (
            db.scalar(
                visible_recipes.where(Recipe.thumb_path.is_not(None))
                .order_by(RecipeCollectionItem.added_at.desc())
                .limit(1)
            )
            if recipe_count
            else None
        )
        result.append(
            CollectionSummary(
                collection=collection,
                count=count,
                cover_video_id=cover,
                contains=(collection.id in containing) if asked else None,
                recipe_count=recipe_count,
                cover_recipe_id=recipe_cover,
            )
        )
    return result


def _clean_name(name: str) -> str:
    name = " ".join(name.split())
    if not name:
        raise CollectionError("Give the collection a name.")
    if len(name) > MAX_NAME:
        raise CollectionError(f"Names can be at most {MAX_NAME} characters.")
    return name


def _name_taken(db: Session, user_id: int, name: str, except_id: int | None = None) -> bool:
    query = select(Collection.id).where(
        Collection.user_id == user_id, func.lower(Collection.name) == name.lower()
    )
    if except_id is not None:
        query = query.where(Collection.id != except_id)
    return db.scalar(query) is not None


def create_collection(db: Session, user_id: int, name: str) -> Collection:
    name = _clean_name(name)
    ensure_builtin(db, user_id)
    if _name_taken(db, user_id, name):
        raise CollectionError("You already have a collection with that name.")
    count = db.scalar(select(func.count()).where(Collection.user_id == user_id)) or 0
    if count >= MAX_COLLECTIONS:
        raise CollectionError("That's too many collections.")
    last = db.scalar(select(func.max(Collection.sort_order)).where(Collection.user_id == user_id))
    collection = Collection(
        user_id=user_id, name=name, kind=COLLECTION_CUSTOM, sort_order=(last or 0) + 1
    )
    db.add(collection)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise CollectionError("You already have a collection with that name.") from None
    return collection


def update_collection(
    db: Session,
    collection: Collection,
    *,
    name: str | None = None,
    sort_order: int | None = None,
    feed_sort: str | None = None,
    new_only: bool | None = None,
) -> Collection:
    if name is not None:
        name = _clean_name(name)
        if name != collection.name:
            if collection.kind != COLLECTION_CUSTOM:
                raise CollectionError(f"{collection.name} can't be renamed.")
            if _name_taken(db, collection.user_id, name, except_id=collection.id):
                raise CollectionError("You already have a collection with that name.")
            collection.name = name
    if sort_order is not None:
        collection.sort_order = sort_order
    if feed_sort is not None:
        collection.feed_sort = feed_sort
    if new_only is not None:
        collection.new_only = new_only
    db.commit()
    return collection


def delete_collection(db: Session, collection: Collection) -> None:
    if collection.kind != COLLECTION_CUSTOM:
        raise CollectionError(f"{collection.name} can't be deleted.")
    db.delete(collection)
    db.commit()


def add_by_hand(db: Session, collection: Collection, video_id: int) -> bool:
    if collection.kind == COLLECTION_LIKED:
        raise CollectionError("Like a video to add it to Liked.")
    added = add_item(db, collection, video_id)
    db.commit()
    return added


def remove_by_hand(db: Session, collection: Collection, video_id: int) -> None:
    if collection.kind == COLLECTION_LIKED:
        raise CollectionError("Remove the like to take a video out of Liked.")
    remove_item(db, collection, video_id)
    db.commit()
