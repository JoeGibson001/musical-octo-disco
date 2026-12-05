"""Admin API for the advanced admin page: videos, tags and creators.

Under /api/v1/admin like the rest of the admin API: admin role and CSRF checked
on every route.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status

from app.deps import DbDep, csrf_protect, require_admin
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
from app.services import catalogue
from app.services.catalogue import VideoRow
from app.services.importer_client import ImporterClient, ImporterError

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


# --- videos ------------------------------------------------------------------------------


@router.get("/videos", response_model=VideoPage)
def list_videos(
    db: DbDep,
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
        )
    )
    return VideoPage(total=total, items=[VideoAdminOut.build(r) for r in rows])


def _video_out(db: DbDep, video_id: int) -> VideoAdminOut:
    video = _call(lambda: catalogue.get_video(db, video_id))
    likes, dislikes = catalogue.video_counts(db, video.id)
    return VideoAdminOut.build(VideoRow(video, likes, dislikes))


@router.get("/videos/{video_id}", response_model=VideoAdminOut)
def get_video(video_id: int, db: DbDep) -> VideoAdminOut:
    return _video_out(db, video_id)


@router.patch("/videos/{video_id}", response_model=VideoAdminOut)
def update_video(video_id: int, body: VideoPatch, db: DbDep) -> VideoAdminOut:
    """Edit the title, re-tag (the list replaces the video's tags) or hide / unhide."""
    video = _call(lambda: catalogue.get_video(db, video_id))
    _call(
        lambda: catalogue.update_video(
            db, video, title=body.title, tags=body.tags, status=body.status
        )
    )
    return _video_out(db, video_id)


@router.delete("/videos/{video_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_video(video_id: int, db: DbDep, request: Request) -> Response:
    """Delete the video: the importer removes its files (and won't fetch it again),
    then its rows go. If the importer can't be reached, nothing is deleted."""
    video = _call(lambda: catalogue.get_video(db, video_id))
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
        )
    )
    return TagPage(total=total, items=[TagAdminOut.build(r) for r in rows])


@router.get("/tags/similar", response_model=list[list[TagAdminOut]])
def similar_tags(db: DbDep) -> list[list[TagAdminOut]]:
    """Groups of tags whose names differ only in spacing, punctuation, case or a plural
    's'. The first tag in each group is the suggested one to keep."""
    return [[TagAdminOut.build(r) for r in group] for group in catalogue.similar_tags(db)]


@router.patch("/tags/{tag_id}", response_model=TagAdminOut)
def update_tag(tag_id: int, body: TagPatch, db: DbDep) -> TagAdminOut:
    tag = _call(lambda: catalogue.get_tag(db, tag_id))
    _call(lambda: catalogue.update_tag(db, tag, name=body.name, is_hidden=body.is_hidden))
    return TagAdminOut.build(catalogue.tag_row(db, tag))


@router.post("/tags/merge", response_model=TagAdminOut)
def merge_tags(body: MergeIn, db: DbDep) -> TagAdminOut:
    """Fold source_ids into target_id: their videos get the target tag, then they go."""
    target = _call(lambda: catalogue.get_tag(db, body.target_id))
    _call(lambda: catalogue.merge_tags(db, target, body.source_ids))
    return TagAdminOut.build(catalogue.tag_row(db, target))


@router.delete("/tags/{tag_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_tag(tag_id: int, db: DbDep) -> Response:
    tag = _call(lambda: catalogue.get_tag(db, tag_id))
    catalogue.delete_tag(db, tag)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# --- creators ----------------------------------------------------------------------------


@router.get("/creators", response_model=CreatorPage)
def list_creators(
    db: DbDep,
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
        )
    )
    return CreatorPage(total=total, items=[CreatorAdminOut.build(r) for r in rows])


@router.patch("/creators/{creator_id}", response_model=CreatorAdminOut)
def update_creator(creator_id: int, body: CreatorPatch, db: DbDep) -> CreatorAdminOut:
    creator = _call(lambda: catalogue.get_creator(db, creator_id))
    _call(lambda: catalogue.update_creator(db, creator, name=body.name, is_hidden=body.is_hidden))
    return CreatorAdminOut.build(catalogue.creator_row(db, creator))


@router.post("/creators/merge", response_model=CreatorAdminOut)
def merge_creators(body: MergeIn, db: DbDep) -> CreatorAdminOut:
    """Fold source_ids into target_id (same source only): their videos move to it."""
    target = _call(lambda: catalogue.get_creator(db, body.target_id))
    _call(lambda: catalogue.merge_creators(db, target, body.source_ids))
    return CreatorAdminOut.build(catalogue.creator_row(db, target))
