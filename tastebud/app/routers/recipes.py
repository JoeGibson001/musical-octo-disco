"""Recipe card feed API: /api/v1/recipes (CLAUDE.md section 17)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, status

from app.deps import DbDep, SettingsDep, UserDep, ViewerDep, csrf_protect
from app.models import Collection, Creator, Mood, Recipe, Source, Tag, User
from app.schemas.feed import VerdictIn
from app.schemas.recipes import (
    RecipeCategoriesOut,
    RecipeCategoryOut,
    RecipeCollectionItemOut,
    RecipeFavouriteOut,
    RecipeFeedOut,
    RecipeOut,
    RecipeVerdictOut,
)
from app.services import collections, feed, recipes, visibility

router = APIRouter(prefix="/api/v1/recipes", tags=["recipes"], dependencies=[Depends(csrf_protect)])

_FILTER_MODELS = {
    "creator": Creator,
    "tag": Tag,
    "source": Source,
    "collection": Collection,
    "mood": Mood,
}
_HISTORY_TITLES = {"disliked": "Disliked recipes", "history": "Recipes you've judged"}


def _out(db: DbDep, user: User | None, items: list[Recipe]) -> list[RecipeOut]:
    ids = [r.id for r in items]
    kinds = recipes.tag_kinds(db, ids)
    mine = recipes.verdicts_for(db, user.id, ids) if user else {}
    hearts = collections.favourite_recipe_ids(db, user.id, ids) if user else set()
    return [RecipeOut.from_recipe(r, kinds[r.id], mine.get(r.id), r.id in hearts) for r in items]


@router.get("/feed", response_model=RecipeFeedOut)
def get_feed(
    viewer: ViewerDep,
    db: DbDep,
    settings: SettingsDep,
    filter: str | None = None,
    cursor: str | None = None,
    exclude: str | None = None,
    category: int | None = None,
    sort: str | None = None,
    new_only: bool | None = None,
    seed: int = Query(default=0, ge=0, le=2_000_000_000),
    limit: int = feed.PAGE_SIZE,
) -> RecipeFeedOut:
    """A page of recipe cards. Same filters and paging as the video feed: the main feed
    shows recipes you haven't judged yet (pass exclude = the ids you already have).
    category = a tag id from /categories narrows the main feed to that tag.
    Collections and moods: sort, new_only and seed as for the video feed."""
    view = None
    try:
        flt = feed.parse_filter(filter)
        rule = visibility.rule_for(db, viewer.user)
        if flt is None:
            items, next_cursor = recipes.main_feed(
                db, viewer.user, rule, settings, feed.parse_exclude(exclude), limit, category
            )
        else:
            view = feed.view_for_filter(db, viewer.user, flt, sort, new_only, seed)
            items, next_cursor = recipes.filtered_feed(
                db, viewer.user, rule, flt, cursor, limit, view, feed.parse_exclude(exclude)
            )
    except feed.FeedError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from None
    except feed.FeedNotFoundError:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not found.") from None
    title = None
    if flt is None and category is not None:
        tag = db.get(Tag, category)
        if tag is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Not found.")
        title = tag.name
    elif flt is not None and flt.kind in _HISTORY_TITLES:
        title = _HISTORY_TITLES[flt.kind]
    elif flt is not None:
        entity = db.get(_FILTER_MODELS[flt.kind], flt.id)
        title = getattr(entity, "name", None)
        if flt.kind == "tag" and title:
            title = f"#{title}"
        if isinstance(entity, Mood) and entity.icon:
            title = f"{entity.icon} {title}"
    return RecipeFeedOut(
        items=_out(db, viewer.user, items),
        next_cursor=next_cursor,
        filter=str(flt) if flt else None,
        title=title,
        category=category if flt is None else None,
        sort=view.sort if view else None,
        new_only=view.new_only if view else None,
    )


@router.get("/categories", response_model=RecipeCategoriesOut)
def get_categories(viewer: ViewerDep, db: DbDep) -> RecipeCategoriesOut:
    """Tags to pick a category by (course, cuisine, site category, ingredient), with the
    number of recipes each would show: for a user, the ones they haven't judged yet."""
    rule = visibility.rule_for(db, viewer.user)
    rows = recipes.categories(db, viewer.user, rule)
    return RecipeCategoriesOut(
        items=[RecipeCategoryOut(id=c.id, name=c.name, kind=c.kind, count=c.count) for c in rows]
    )


def _recipe_or_404(db: DbDep, user: User | None, recipe_id: int) -> Recipe:
    recipe = recipes.viewable_recipe(db, user, recipe_id)
    if recipe is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Recipe not found.")
    return recipe


@router.get("/{recipe_id}", response_model=RecipeOut)
def get_recipe(recipe_id: int, viewer: ViewerDep, db: DbDep) -> RecipeOut:
    recipe = _recipe_or_404(db, viewer.user, recipe_id)
    return _out(db, viewer.user, [recipe])[0]


@router.put("/{recipe_id}/verdict", response_model=RecipeVerdictOut)
def put_verdict(recipe_id: int, body: VerdictIn, user: UserDep, db: DbDep) -> RecipeVerdictOut:
    """Like or dislike. Liking adds the recipe to your Liked collection."""
    recipe = _recipe_or_404(db, user, recipe_id)
    previous = recipes.set_verdict(db, user, recipe, body.value)
    return RecipeVerdictOut(recipe_id=recipe.id, verdict=body.value, previous=previous)  # type: ignore[arg-type]


@router.delete("/{recipe_id}/verdict", response_model=RecipeVerdictOut)
def delete_verdict(recipe_id: int, user: UserDep, db: DbDep) -> RecipeVerdictOut:
    """Undo: the recipe goes back to unjudged (and back into the main feed)."""
    recipe = _recipe_or_404(db, user, recipe_id)
    previous = recipes.clear_verdict(db, user, recipe)
    return RecipeVerdictOut(recipe_id=recipe.id, verdict=None, previous=previous)  # type: ignore[arg-type]


@router.put("/{recipe_id}/favourite", response_model=RecipeFavouriteOut)
def put_favourite(recipe_id: int, user: UserDep, db: DbDep) -> RecipeFavouriteOut:
    recipe = _recipe_or_404(db, user, recipe_id)
    collections.set_recipe_favourite(db, user.id, recipe.id, True)
    return RecipeFavouriteOut(recipe_id=recipe.id, favourite=True)


@router.delete("/{recipe_id}/favourite", response_model=RecipeFavouriteOut)
def delete_favourite(recipe_id: int, user: UserDep, db: DbDep) -> RecipeFavouriteOut:
    recipe = _recipe_or_404(db, user, recipe_id)
    collections.set_recipe_favourite(db, user.id, recipe.id, False)
    return RecipeFavouriteOut(recipe_id=recipe.id, favourite=False)


def _owned_collection(db: DbDep, user: User, collection_id: int) -> Collection:
    try:
        return collections.get_owned(db, user.id, collection_id)
    except collections.CollectionNotFoundError:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Collection not found.") from None


@router.put("/{recipe_id}/collections/{collection_id}", response_model=RecipeCollectionItemOut)
def add_to_collection(
    recipe_id: int, collection_id: int, user: UserDep, db: DbDep
) -> RecipeCollectionItemOut:
    collection = _owned_collection(db, user, collection_id)
    recipe = _recipe_or_404(db, user, recipe_id)
    try:
        collections.add_recipe_by_hand(db, collection, recipe.id)
    except collections.CollectionError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from None
    return RecipeCollectionItemOut(collection_id=collection.id, recipe_id=recipe.id, contains=True)


@router.delete("/{recipe_id}/collections/{collection_id}", response_model=RecipeCollectionItemOut)
def remove_from_collection(
    recipe_id: int, collection_id: int, user: UserDep, db: DbDep
) -> RecipeCollectionItemOut:
    collection = _owned_collection(db, user, collection_id)
    try:
        collections.remove_recipe_by_hand(db, collection, recipe_id)
    except collections.CollectionError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from None
    return RecipeCollectionItemOut(collection_id=collection.id, recipe_id=recipe_id, contains=False)
