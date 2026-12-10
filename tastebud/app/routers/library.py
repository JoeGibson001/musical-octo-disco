"""Collections, moods and the Taste screen: /api/v1 (logged-in users)."""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy import func, select

from app.deps import DbDep, UserDep, ViewerDep, csrf_protect
from app.models import (
    COLLECTION_CUSTOM,
    COLLECTION_LIKED,
    MOOD_FOLLOWING,
    Collection,
    Mood,
    Recipe,
    User,
    Video,
)
from app.schemas.library import (
    CollectionIn,
    CollectionItemOut,
    CollectionOut,
    CollectionPatch,
    EntityOut,
    HiddenOut,
    MoodIn,
    MoodOut,
    MoodPatch,
    RuleIn,
    RuleOut,
)
from app.services import collections, feed, moods, recipes, taste, visibility

router = APIRouter(prefix="/api/v1", dependencies=[Depends(csrf_protect)])


def _bad(exc: Exception) -> HTTPException:
    return HTTPException(status.HTTP_400_BAD_REQUEST, str(exc))


def _not_found(what: str) -> HTTPException:
    return HTTPException(status.HTTP_404_NOT_FOUND, f"{what} not found.")


# --- collections -----------------------------------------------------------------------


def _cover(summary: collections.CollectionSummary) -> str | None:
    if summary.cover_video_id:
        return f"/media/thumbs/{summary.cover_video_id}"
    if summary.cover_recipe_id:
        return f"/media/recipe-thumbs/{summary.cover_recipe_id}"
    return None


def _collection_out(summary: collections.CollectionSummary) -> CollectionOut:
    c = summary.collection
    return CollectionOut(
        id=c.id,
        name=c.name,
        kind=c.kind,  # type: ignore[arg-type]
        sort_order=c.sort_order,
        count=summary.count,
        cover_url=_cover(summary),
        can_add=c.kind != COLLECTION_LIKED,
        editable=c.kind == COLLECTION_CUSTOM,
        contains=summary.contains,
        recipe_count=summary.recipe_count,
        feed_sort=c.feed_sort or feed.DEFAULT_SORT["collection"],  # type: ignore[arg-type]
        new_only=c.new_only,
    )


def _owned_collection(db: DbDep, user: User, collection_id: int) -> Collection:
    try:
        return collections.get_owned(db, user.id, collection_id)
    except collections.CollectionNotFoundError:
        raise _not_found("Collection") from None


def _summary(db: DbDep, user: User, collection_id: int) -> CollectionOut:
    rule = visibility.rule_for(db, user)
    for summary in collections.list_collections(db, user.id, rule):
        if summary.collection.id == collection_id:
            return _collection_out(summary)
    raise _not_found("Collection")


@router.get("/collections", response_model=list[CollectionOut], tags=["collections"])
def list_collections(
    user: UserDep, db: DbDep, video_id: int | None = None, recipe_id: int | None = None
) -> list[CollectionOut]:
    """Your collections. With video_id or recipe_id, each says whether it holds it."""
    rule = visibility.rule_for(db, user)
    summaries = collections.list_collections(db, user.id, rule, video_id, recipe_id)
    return [_collection_out(s) for s in summaries]


@router.post(
    "/collections",
    response_model=CollectionOut,
    status_code=status.HTTP_201_CREATED,
    tags=["collections"],
)
def create_collection(body: CollectionIn, user: UserDep, db: DbDep) -> CollectionOut:
    try:
        collection = collections.create_collection(db, user.id, body.name)
    except collections.CollectionError as exc:
        raise _bad(exc) from None
    return _summary(db, user, collection.id)


@router.patch("/collections/{collection_id}", response_model=CollectionOut, tags=["collections"])
def update_collection(
    collection_id: int, body: CollectionPatch, user: UserDep, db: DbDep
) -> CollectionOut:
    """Rename (custom collections only), move it in the list, or set how its feed is
    shown (feed_sort, new_only)."""
    collection = _owned_collection(db, user, collection_id)
    try:
        collections.update_collection(
            db,
            collection,
            name=body.name,
            sort_order=body.sort_order,
            feed_sort=body.feed_sort,
            new_only=body.new_only,
        )
    except collections.CollectionError as exc:
        raise _bad(exc) from None
    return _summary(db, user, collection.id)


@router.delete(
    "/collections/{collection_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    tags=["collections"],
)
def delete_collection(collection_id: int, user: UserDep, db: DbDep) -> Response:
    collection = _owned_collection(db, user, collection_id)
    try:
        collections.delete_collection(db, collection)
    except collections.CollectionError as exc:
        raise _bad(exc) from None
    return Response(status_code=status.HTTP_204_NO_CONTENT)


def _viewable(db: DbDep, user: User, video_id: int) -> Video:
    video = feed.viewable_video(db, user, video_id)
    if video is None:
        raise _not_found("Video")
    return video


@router.put(
    "/collections/{collection_id}/items/{video_id}",
    response_model=CollectionItemOut,
    tags=["collections"],
)
def add_collection_item(
    collection_id: int, video_id: int, user: UserDep, db: DbDep
) -> CollectionItemOut:
    collection = _owned_collection(db, user, collection_id)
    video = _viewable(db, user, video_id)
    try:
        collections.add_by_hand(db, collection, video.id)
    except collections.CollectionError as exc:
        raise _bad(exc) from None
    return CollectionItemOut(collection_id=collection.id, video_id=video.id, contains=True)


@router.delete(
    "/collections/{collection_id}/items/{video_id}",
    response_model=CollectionItemOut,
    tags=["collections"],
)
def remove_collection_item(
    collection_id: int, video_id: int, user: UserDep, db: DbDep
) -> CollectionItemOut:
    collection = _owned_collection(db, user, collection_id)
    try:
        collections.remove_by_hand(db, collection, video_id)
    except collections.CollectionError as exc:
        raise _bad(exc) from None
    return CollectionItemOut(collection_id=collection.id, video_id=video_id, contains=False)


# --- moods -------------------------------------------------------------------------------


def _mood_counts(db: DbDep, user: User, mood: Mood) -> tuple[int, int, str | None]:
    """Videos and recipes in the mood that the user can see (as its feeds show them),
    and its cover: the most popular video's thumbnail, else the most popular recipe's."""
    rule = visibility.rule_for(db, user)
    videos = feed.visible_videos(rule).where(moods.clause(mood), taste.not_hidden_by(user.id))
    count = db.scalar(select(func.count()).select_from(videos.subquery())) or 0
    cover_url = None
    if count:
        cover = db.scalar(
            videos.where(Video.thumb_path.is_not(None))
            .with_only_columns(Video.id)
            .order_by(Video.popularity.desc().nulls_last(), Video.id.desc())
            .limit(1)
        )
        cover_url = f"/media/thumbs/{cover}" if cover else None
    found = recipes.visible_recipes(rule).where(
        recipes.mood_clause(mood), recipes.not_hidden_by(user.id)
    )
    recipe_count = db.scalar(select(func.count()).select_from(found.subquery())) or 0
    if recipe_count and cover_url is None:
        cover = db.scalar(
            found.where(Recipe.thumb_path.is_not(None))
            .with_only_columns(Recipe.id)
            .order_by(Recipe.popularity.desc().nulls_last(), Recipe.id.desc())
            .limit(1)
        )
        cover_url = f"/media/recipe-thumbs/{cover}" if cover else None
    return count, recipe_count, cover_url


def _seen_rules(db: DbDep, user: User, items: list[Mood]) -> set[tuple[str, int]]:
    """The mood rules whose creator or tag this user may see by name."""
    rule = visibility.rule_for(db, user)
    seen: set[tuple[str, int]] = set()
    for kind in ("creator", "tag"):
        ids = {r.entity_id for mood in items for r in mood.rules if r.entity_type == kind}
        seen |= {(kind, id_) for id_ in taste.visible_ids(db, rule, kind, ids)}
    return seen


def _rules_in(
    db: DbDep, user: User, rules: list[RuleIn] | None, mood: Mood | None = None
) -> list[tuple[str, int]] | None:
    """Rules sent for a mood: only creators and tags the user can see. Rules already on
    the mood that they can no longer see (not shown to them) are kept."""
    if rules is None:
        return None
    wanted = [(r.entity_type, r.entity_id) for r in rules]
    seen = _seen_rules(db, user, [mood] if mood else [])
    rule = visibility.rule_for(db, user)
    for kind in ("creator", "tag"):
        ids = {id_ for k, id_ in wanted if k == kind and (k, id_) not in seen}
        if ids - taste.visible_ids(db, rule, kind, ids):
            raise HTTPException(status.HTTP_400_BAD_REQUEST, f"Unknown {kind}.")
    if mood is not None:
        wanted += [
            (r.entity_type, r.entity_id)
            for r in mood.rules
            if (r.entity_type, r.entity_id) not in seen
        ]
    return wanted


def _moods_out(db: DbDep, items: list[Mood], user: User) -> list[MoodOut]:
    names = moods.rule_names(db, items)
    seen = _seen_rules(db, user, items)
    result = []
    for mood in items:
        count, recipe_count, cover_url = _mood_counts(db, user, mood)
        rules = [
            RuleOut(
                entity_type=r.entity_type,  # type: ignore[arg-type]
                entity_id=r.entity_id,
                name=names.get((r.entity_type, r.entity_id), "?"),
            )
            for r in mood.rules
            if (r.entity_type, r.entity_id) in seen
        ]
        rules.sort(key=lambda r: (r.entity_type, r.name.lower()))
        result.append(
            MoodOut(
                id=mood.id,
                name=mood.name,
                icon=mood.icon,
                kind=mood.kind,  # type: ignore[arg-type]
                mode=mood.mode,  # type: ignore[arg-type]
                sort_order=mood.sort_order,
                rules=rules,
                feed_sort=mood.feed_sort or feed.DEFAULT_SORT["mood"],  # type: ignore[arg-type]
                new_only=mood.new_only,
                count=count,
                recipe_count=recipe_count,
                cover_url=cover_url,
            )
        )
    return result


def _owned_mood(db: DbDep, user: User, mood_id: int) -> Mood:
    try:
        return moods.get_owned(db, user.id, mood_id)
    except moods.MoodNotFoundError:
        raise _not_found("Mood") from None


@router.get("/moods", response_model=list[MoodOut], tags=["moods"])
def list_moods(user: UserDep, db: DbDep) -> list[MoodOut]:
    items = moods.list_moods(db, user.id)
    if not user.can_request:
        # Only requesters and up can follow creators, so Following would stay empty.
        items = [m for m in items if m.kind != MOOD_FOLLOWING or m.rules]
    return _moods_out(db, items, user)


@router.post("/moods", response_model=MoodOut, status_code=status.HTTP_201_CREATED, tags=["moods"])
def create_mood(body: MoodIn, user: UserDep, db: DbDep) -> MoodOut:
    try:
        mood = moods.create_mood(
            db,
            user.id,
            body.name,
            body.icon,
            _rules_in(db, user, body.rules) or [],
            feed_sort=body.feed_sort,
            new_only=body.new_only,
            mode=body.mode,
        )
    except moods.MoodError as exc:
        raise _bad(exc) from None
    return _moods_out(db, [mood], user)[0]


@router.patch("/moods/{mood_id}", response_model=MoodOut, tags=["moods"])
def update_mood(mood_id: int, body: MoodPatch, user: UserDep, db: DbDep) -> MoodOut:
    mood = _owned_mood(db, user, mood_id)
    try:
        moods.update_mood(
            db,
            mood,
            name=body.name,
            icon=body.icon,
            sort_order=body.sort_order,
            rules=_rules_in(db, user, body.rules, mood),
            feed_sort=body.feed_sort,
            new_only=body.new_only,
            mode=body.mode,
        )
    except moods.MoodError as exc:
        raise _bad(exc) from None
    return _moods_out(db, [mood], user)[0]


@router.delete("/moods/{mood_id}", status_code=status.HTTP_204_NO_CONTENT, tags=["moods"])
def delete_mood(mood_id: int, user: UserDep, db: DbDep) -> Response:
    try:
        moods.delete_mood(db, _owned_mood(db, user, mood_id))
    except moods.MoodError as exc:
        raise _bad(exc) from None
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# --- taste: hidden creators and tags, search ---------------------------------------------


@router.get("/hidden", response_model=list[HiddenOut], tags=["taste"])
def list_hidden(user: UserDep, db: DbDep) -> list[HiddenOut]:
    """Creators and tags you've hidden from your feed and moods."""
    return [
        HiddenOut(entity_type=kind, entity_id=id_, name=name)  # type: ignore[arg-type]
        for kind, id_, name in taste.list_hidden(db, user.id, visibility.rule_for(db, user))
    ]


@router.put(
    "/hidden/{entity_type}/{entity_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    tags=["taste"],
)
def hide(
    entity_type: Literal["creator", "tag"], entity_id: int, user: UserDep, db: DbDep
) -> Response:
    try:
        taste.hide(db, user.id, entity_type, entity_id, visibility.rule_for(db, user))
    except taste.TasteError:
        raise _not_found(entity_type.capitalize()) from None
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.delete(
    "/hidden/{entity_type}/{entity_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    tags=["taste"],
)
def unhide(
    entity_type: Literal["creator", "tag"], entity_id: int, user: UserDep, db: DbDep
) -> Response:
    taste.unhide(db, user.id, entity_type, entity_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/creators", response_model=list[EntityOut], tags=["taste"])
def search_creators(viewer: ViewerDep, db: DbDep, q: str = "", limit: int = 30) -> list[EntityOut]:
    """Creators with videos or recipes you can see, most first (search, building moods).
    Guests too: only what guests can see."""
    return _search(db, viewer.user, "creator", q, limit)


@router.get("/tags", response_model=list[EntityOut], tags=["taste"])
def search_tags(viewer: ViewerDep, db: DbDep, q: str = "", limit: int = 30) -> list[EntityOut]:
    """Tags on videos or recipes you can see, most first (search, building moods).
    Guests too: only what guests can see."""
    return _search(db, viewer.user, "tag", q, limit)


def _search(db: DbDep, user: User | None, kind: str, q: str, limit: int) -> list[EntityOut]:
    rule = visibility.rule_for(db, user)
    return [
        EntityOut(
            entity_type=kind,  # type: ignore[arg-type]
            id=id_,
            name=name,
            handle=handle,
            video_count=videos,
            recipe_count=recipes,
        )
        for id_, name, handle, videos, recipes in taste.search(db, rule, kind, q[:100], limit)
    ]
