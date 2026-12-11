"""Video, thumbnail and creator profile picture files (range requests via FileResponse).

Every request checks the viewer can see the video: anything else is a 404, so
hidden sources don't even reveal that a video exists.
"""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, HTTPException, status
from fastapi.responses import FileResponse

from app.deps import ContentGate, DbDep, SettingsDep, ViewerDep, obsession_guard
from app.models import Creator
from app.services import feed, media, picks, recipes, visibility

router = APIRouter(prefix="/media", include_in_schema=False, dependencies=[ContentGate])

# Private: the response depends on who is asking. A week is fine because a
# video's file never changes under the same id.
CACHE_CONTROL = "private, max-age=604800"
AVATAR_CACHE = "private, max-age=86400"
FALLBACK_CACHE = "private, max-age=3600"


def _resolve(media_dir: Path, relative: str | None) -> Path:
    if not relative:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not Found")
    root = media_dir.resolve()
    path = (root / relative).resolve()
    if not path.is_relative_to(root) or not path.is_file():
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not Found")
    return path


@router.get("/videos/{video_id}")
def video_file(video_id: int, viewer: ViewerDep, db: DbDep, settings: SettingsDep) -> FileResponse:
    video = feed.viewable_video(db, viewer.user, video_id)
    if video is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not Found")
    obsession_guard(db, viewer.user, video.creator_id)
    path = _resolve(settings.media_dir, video.file_path)
    return FileResponse(path, media_type="video/mp4", headers={"Cache-Control": CACHE_CONTROL})


@router.get("/thumbs/{video_id}")
def thumb_file(video_id: int, viewer: ViewerDep, db: DbDep, settings: SettingsDep) -> FileResponse:
    video = feed.viewable_video(db, viewer.user, video_id)
    if video is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not Found")
    obsession_guard(db, viewer.user, video.creator_id)
    path = _resolve(settings.media_dir, video.thumb_path)
    return FileResponse(path, media_type="image/jpeg", headers={"Cache-Control": CACHE_CONTROL})


@router.get("/avatars/{creator_id}")
def avatar_file(
    creator_id: int, viewer: ViewerDep, db: DbDep, settings: SettingsDep
) -> FileResponse:
    """A creator's profile picture, for viewers who can see the creator's source."""
    creator = db.get(Creator, creator_id)
    if creator is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not Found")
    obsession_guard(db, viewer.user, creator.id)
    user = viewer.user
    super_admin = user is not None and user.is_super_admin
    if not super_admin and not visibility.rule_for(db, user).allows(creator.source_id):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not Found")
    # A hidden creator's picture: admins only (the admin page lists hidden creators).
    if creator.is_hidden and not (user is not None and user.is_admin):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not Found")
    if creator.avatar_path and (settings.media_dir / creator.avatar_path).is_file():
        path = _resolve(settings.media_dir, creator.avatar_path)
        # A day, not a week: a creator's picture can be replaced under the same URL.
        return FileResponse(path, media_type="image/jpeg", headers={"Cache-Control": AVATAR_CACHE})
    # No picture from the source: their most popular video's thumbnail (the app crops
    # it to a circle). Cached for an hour, so a real picture or a new favourite shows soon.
    thumb = media.fallback_avatar_thumb(db, creator.id)
    path = _resolve(settings.media_dir, thumb)
    return FileResponse(path, media_type="image/jpeg", headers={"Cache-Control": FALLBACK_CACHE})


@router.get("/pick-thumbs/{pick_id}")
def pick_thumb_file(
    pick_id: int, viewer: ViewerDep, db: DbDep, settings: SettingsDep
) -> FileResponse:
    """A movie or series poster (or a date idea's picture), for viewers who can see it."""
    obsession_guard(db, viewer.user, None)
    pick = picks.viewable_pick(db, viewer.user, pick_id)
    if pick is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not Found")
    path = _resolve(settings.media_dir, pick.thumb_path)
    return FileResponse(path, media_type="image/jpeg", headers={"Cache-Control": CACHE_CONTROL})


@router.get("/recipe-thumbs/{recipe_id}")
def recipe_thumb_file(
    recipe_id: int, viewer: ViewerDep, db: DbDep, settings: SettingsDep
) -> FileResponse:
    """A recipe's photo, for viewers who can see the recipe."""
    obsession_guard(db, viewer.user, None)
    recipe = recipes.viewable_recipe(db, viewer.user, recipe_id)
    if recipe is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not Found")
    path = _resolve(settings.media_dir, recipe.thumb_path)
    return FileResponse(path, media_type="image/jpeg", headers={"Cache-Control": CACHE_CONTROL})
