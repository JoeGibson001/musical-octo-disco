"""Admin API for the advanced admin page: videos, tags and creators.

Under /api/v1/admin like the rest of the admin API: admin role and CSRF checked
on every route. Limited admins see only their own sources (services/scope.py), and
the video tools (videos, tags, creators) only if videos are on for their account.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status

from app.deps import AdminDep, DbDep, csrf_protect, require_admin
from app.models import Recipe, User
from app.schemas.catalogue import (
    CreatorAdminOut,
    CreatorPage,
    CreatorPatch,
    MergeIn,
    TagAdminOut,
    TagPage,
    TagPatch,
    VideoAdminOut,
    VideoPage,
    VideoPatch,
)
from app.schemas.recipes import RecipeAdminOut, RecipePage, RecipePatch, RecipeTagRef
from app.services import catalogue, recipes, scope
from app.services.catalogue import VideoRow
from app.services.importer_client import ImporterClient, ImporterError
from app.services.visibility import Rule

router = APIRouter(
    prefix="/api/v1/admin",
    tags=["admin"],
    dependencies=[Depends(require_admin), Depends(csrf_protect)],
)

Offset = Annotated[int, Query(ge=0)]
Limit = Annotated[int, Query(ge=1, le=catalogue.MAX_PAGE)]
Search = Annotated[str, Query(max_length=200)]


def _call[T](fn: Callable[[], T]) -> T:
    try:
        return fn()
    except catalogue.CatalogueNotFoundError:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not found.") from None
    except catalogue.CatalogueConflictError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from None
    except catalogue.CatalogueError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from None


def _video_scope(db: DbDep, actor: User) -> Rule | None:
    """The actor's scope for the video tools; limited admins without videos get 403."""
    rule = scope.rule(db, actor)
    if rule is not None and not rule.videos:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Videos are off for your account.")
    return rule


def _check(found: bool) -> None:
    if not found:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not found.")


# --- videos ------------------------------------------------------------------------------


@router.get("/videos", response_model=VideoPage)
def list_videos(
    db: DbDep,
    actor: AdminDep,
    q: Search = "",
    source_id: int | None = None,
    creator_id: int | None = None,
    tag_id: int | None = None,
    status_: Annotated[str | None, Query(alias="status")] = None,
    sort: str = "imported",
    order: str = "desc",
    offset: Offset = 0,
    limit: Limit = 50,
) -> VideoPage:
    """Every video (any source, any status) with Tastebud users' likes and dislikes."""
    total, rows = _call(
        lambda: catalogue.list_videos(
            db,
            q=q,
            source_id=source_id,
            creator_id=creator_id,
            tag_id=tag_id,
            status=status_,
            sort=sort,
            descending=order != "asc",
            offset=offset,
            limit=limit,
            scope=_video_scope(db, actor),
        )
    )
    return VideoPage(total=total, items=[VideoAdminOut.build(r) for r in rows])


def _video_out(db: DbDep, video_id: int) -> VideoAdminOut:
    video = _call(lambda: catalogue.get_video(db, video_id))
    return _video_row(db, video)


def _video_row(db: DbDep, video: Any) -> VideoAdminOut:
    likes, dislikes = catalogue.video_counts(db, video.id)
    return VideoAdminOut.build(VideoRow(video, likes, dislikes))


@router.get("/videos/{video_id}", response_model=VideoAdminOut)
def get_video(video_id: int, db: DbDep, actor: AdminDep) -> VideoAdminOut:
    return _video_row(db, _scoped_video(db, actor, video_id))


def _scoped_video(db: DbDep, actor: User, video_id: int) -> Any:
    video = _call(lambda: catalogue.get_video(db, video_id))
    _check(scope.allows(_video_scope(db, actor), video.source_id))
    return video


@router.patch("/videos/{video_id}", response_model=VideoAdminOut)
def update_video(video_id: int, body: VideoPatch, db: DbDep, actor: AdminDep) -> VideoAdminOut:
    """Edit the title, re-tag (the list replaces the video's tags) or hide / unhide."""
    video = _scoped_video(db, actor, video_id)
    _call(
        lambda: catalogue.update_video(
            db, video, title=body.title, tags=body.tags, status=body.status
        )
    )
    return _video_out(db, video_id)


@router.delete("/videos/{video_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_video(video_id: int, db: DbDep, actor: AdminDep, request: Request) -> Response:
    """Delete the video: the importer removes its files (and won't fetch it again),
    then its rows go. If the importer can't be reached, nothing is deleted."""
    video = _scoped_video(db, actor, video_id)
    importer: ImporterClient = request.app.state.importer
    try:
        importer.delete_video_files(video.platform, video.external_id)
    except ImporterError as exc:
        raise HTTPException(
            status.HTTP_502_BAD_GATEWAY, f"Importer: {exc.detail}. Nothing was deleted."
        ) from None
    catalogue.delete_video(db, video)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# --- tags --------------------------------------------------------------------------------


@router.get("/tags", response_model=TagPage)
def list_tags(
    db: DbDep,
    actor: AdminDep,
    q: Search = "",
    sort: str = "likes",
    order: str = "desc",
    hidden: bool | None = None,
    offset: Offset = 0,
    limit: Limit = 100,
) -> TagPage:
    """Tags with their video count and Tastebud users' likes and dislikes."""
    total, rows = _call(
        lambda: catalogue.list_tags(
            db,
            q=q,
            sort=sort,
            descending=order != "asc",
            hidden=hidden,
            offset=offset,
            limit=limit,
            scope=_video_scope(db, actor),
        )
    )
    return TagPage(total=total, items=[TagAdminOut.build(r) for r in rows])


@router.get("/tags/similar", response_model=list[list[TagAdminOut]])
def similar_tags(db: DbDep, actor: AdminDep) -> list[list[TagAdminOut]]:
    """Groups of tags whose names differ only in spacing, punctuation, case or a plural
    's'. The first tag in each group is the suggested one to keep."""
    groups = catalogue.similar_tags(db, _video_scope(db, actor))
    return [[TagAdminOut.build(r) for r in group] for group in groups]


def _scoped_tag(db: DbDep, rule: Rule | None, tag_id: int) -> Any:
    tag = _call(lambda: catalogue.get_tag(db, tag_id))
    _check(catalogue.tag_in_scope(db, rule, tag.id))
    return tag


@router.patch("/tags/{tag_id}", response_model=TagAdminOut)
def update_tag(tag_id: int, body: TagPatch, db: DbDep, actor: AdminDep) -> TagAdminOut:
    rule = _video_scope(db, actor)
    tag = _scoped_tag(db, rule, tag_id)
    _call(lambda: catalogue.update_tag(db, tag, name=body.name, is_hidden=body.is_hidden))
    return TagAdminOut.build(catalogue.tag_row(db, tag, rule))


@router.post("/tags/merge", response_model=TagAdminOut)
def merge_tags(body: MergeIn, db: DbDep, actor: AdminDep) -> TagAdminOut:
    """Fold source_ids into target_id: their videos get the target tag, then they go."""
    rule = _video_scope(db, actor)
    target = _scoped_tag(db, rule, body.target_id)
    for tag_id in body.source_ids:
        _scoped_tag(db, rule, tag_id)
    _call(lambda: catalogue.merge_tags(db, target, body.source_ids))
    return TagAdminOut.build(catalogue.tag_row(db, target, rule))


@router.delete("/tags/{tag_id}/aliases/{name}", response_model=TagAdminOut)
def remove_tag_alias(tag_id: int, name: str, db: DbDep, actor: AdminDep) -> TagAdminOut:
    """Drop a merge rule, so imports with that name get a tag of their own again."""
    rule = _video_scope(db, actor)
    tag = _scoped_tag(db, rule, tag_id)
    _call(lambda: catalogue.remove_tag_alias(db, tag, name))
    return TagAdminOut.build(catalogue.tag_row(db, tag, rule))


@router.delete("/tags/{tag_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_tag(tag_id: int, db: DbDep, actor: AdminDep) -> Response:
    tag = _scoped_tag(db, _video_scope(db, actor), tag_id)
    catalogue.delete_tag(db, tag)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# --- creators ----------------------------------------------------------------------------


@router.get("/creators", response_model=CreatorPage)
def list_creators(
    db: DbDep,
    actor: AdminDep,
    q: Search = "",
    source_id: int | None = None,
    sort: str = "likes",
    order: str = "desc",
    hidden: bool | None = None,
    offset: Offset = 0,
    limit: Limit = 100,
) -> CreatorPage:
    """Creators with their video count and Tastebud users' likes and dislikes."""
    total, rows = _call(
        lambda: catalogue.list_creators(
            db,
            q=q,
            source_id=source_id,
            sort=sort,
            descending=order != "asc",
            hidden=hidden,
            offset=offset,
            limit=limit,
            scope=_video_scope(db, actor),
        )
    )
    return CreatorPage(total=total, items=[CreatorAdminOut.build(r) for r in rows])


def _scoped_creator(db: DbDep, actor: User, creator_id: int) -> Any:
    creator = _call(lambda: catalogue.get_creator(db, creator_id))
    _check(scope.allows(_video_scope(db, actor), creator.source_id))
    return creator


@router.patch("/creators/{creator_id}", response_model=CreatorAdminOut)
def update_creator(
    creator_id: int, body: CreatorPatch, db: DbDep, actor: AdminDep
) -> CreatorAdminOut:
    creator = _scoped_creator(db, actor, creator_id)
    _call(lambda: catalogue.update_creator(db, creator, name=body.name, is_hidden=body.is_hidden))
    return CreatorAdminOut.build(catalogue.creator_row(db, creator))


@router.post("/creators/merge", response_model=CreatorAdminOut)
def merge_creators(body: MergeIn, db: DbDep, actor: AdminDep) -> CreatorAdminOut:
    """Fold source_ids into target_id (same source only): their videos move to it."""
    target = _scoped_creator(db, actor, body.target_id)
    for creator_id in body.source_ids:
        _scoped_creator(db, actor, creator_id)
    _call(lambda: catalogue.merge_creators(db, target, body.source_ids))
    return CreatorAdminOut.build(catalogue.creator_row(db, target))


# --- recipes (CLAUDE.md section 17) ------------------------------------------------------


def _recipe_out(db: DbDep, row: recipes.RecipeRow) -> RecipeAdminOut:
    recipe = row.recipe
    kinds = recipes.tag_kinds(db, [recipe.id])[recipe.id]
    return RecipeAdminOut(
        id=recipe.id,
        title=recipe.title,
        source_id=recipe.source_id,
        source_name=recipe.source.name,
        creator_id=recipe.creator_id,
        creator_name=recipe.creator.name if recipe.creator else None,
        status=recipe.status,
        thumb_url=f"/media/recipe-thumbs/{recipe.id}" if recipe.thumb_path else None,
        rating_value=recipe.rating_value,
        rating_count=recipe.rating_count,
        comment_count=recipe.comment_count,
        popularity=recipe.popularity,
        published_at=recipe.published_at,
        imported_at=recipe.imported_at,
        user_likes=row.user_likes,
        user_dislikes=row.user_dislikes,
        tags=sorted(
            (
                RecipeTagRef(id=t.id, name=t.name, kind=kinds.get(t.id, "ingredient"))
                for t in recipe.tags
            ),
            key=lambda t: (t.kind, t.name),
        ),
    )


def _recipe_or_404(db: DbDep, actor: User, recipe_id: int) -> Recipe:
    recipe = db.get(Recipe, recipe_id)
    if recipe is None or not scope.allows(scope.rule(db, actor), recipe.source_id):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not found.")
    return recipe


@router.get("/recipes", response_model=RecipePage)
def list_recipes(
    db: DbDep,
    actor: AdminDep,
    q: Search = "",
    source_id: int | None = None,
    status_: Annotated[str | None, Query(alias="status")] = None,
    sort: str = "imported",
    order: str = "desc",
    offset: Offset = 0,
    limit: Limit = 50,
) -> RecipePage:
    """Every recipe (any source, any status) with Tastebud users' likes and dislikes."""
    rows, total = recipes.list_recipes(
        db,
        q=q,
        status=status_,
        source_id=source_id,
        sort=sort,
        descending=order != "asc",
        offset=offset,
        limit=limit,
        scope=scope.rule(db, actor),
    )
    return RecipePage(total=total, items=[_recipe_out(db, r) for r in rows])


@router.patch("/recipes/{recipe_id}", response_model=RecipeAdminOut)
def update_recipe(recipe_id: int, body: RecipePatch, db: DbDep, actor: AdminDep) -> RecipeAdminOut:
    """Hide or unhide, or fix the title."""
    recipe = _recipe_or_404(db, actor, recipe_id)
    try:
        recipes.update_recipe(db, recipe, status=body.status, title=body.title)
    except recipes.RecipeError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from None
    likes, dislikes = recipes.user_counts(db, recipe.id)
    return _recipe_out(db, recipes.RecipeRow(recipe, likes, dislikes))


@router.delete("/recipes/{recipe_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_recipe(recipe_id: int, db: DbDep, actor: AdminDep, request: Request) -> Response:
    """Delete the recipe: the importer removes its photo and metadata (and won't fetch the
    page again), then its rows go. If the importer can't be reached, nothing is deleted."""
    recipe = _recipe_or_404(db, actor, recipe_id)
    importer: ImporterClient = request.app.state.importer
    try:
        importer.delete_video_files(recipe.platform, recipe.external_id)
    except ImporterError as exc:
        raise HTTPException(
            status.HTTP_502_BAD_GATEWAY, f"Importer: {exc.detail}. Nothing was deleted."
        ) from None
    recipes.delete_recipe(db, recipe)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
