"""Video and thumbnail files, with HTTP range requests (Starlette's FileResponse).

Every request checks the viewer can see the video: anything else is a 404, so
hidden sources don't even reveal that a video exists.
"""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, HTTPException, status
from fastapi.responses import FileResponse

from app.deps import DbDep, SettingsDep, ViewerDep
from app.services import feed

router = APIRouter(prefix="/media", include_in_schema=False)

# Private: the response depends on who is asking. A week is fine because a
# video's file never changes under the same id.
CACHE_CONTROL = "private, max-age=604800"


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
    path = _resolve(settings.media_dir, video.file_path)
    return FileResponse(path, media_type="video/mp4", headers={"Cache-Control": CACHE_CONTROL})


@router.get("/thumbs/{video_id}")
def thumb_file(video_id: int, viewer: ViewerDep, db: DbDep, settings: SettingsDep) -> FileResponse:
    video = feed.viewable_video(db, viewer.user, video_id)
    if video is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not Found")
    path = _resolve(settings.media_dir, video.thumb_path)
    return FileResponse(path, media_type="image/jpeg", headers={"Cache-Control": CACHE_CONTROL})
