"""Internal API for the importer: /internal. Bearer token (IMPORTER_TOKEN) only.

Requests that came through a reverse proxy get 404 (see deps.require_importer_token).
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status

from app.deps import DbDep, require_importer_token
from app.schemas.media import MetricsBulkIn, MetricsBulkOut, VideoIn, VideoRegisteredOut
from app.services import media

router = APIRouter(
    prefix="/internal", tags=["internal"], dependencies=[Depends(require_importer_token)]
)


@router.get("/ping")
def ping() -> dict[str, str]:
    """Lets the importer check that it can reach tastebud and its token works."""
    return {"status": "ok"}


@router.post("/videos", response_model=VideoRegisteredOut)
def register_video(body: VideoIn, db: DbDep) -> VideoRegisteredOut:
    try:
        video, created = media.register_video(db, body)
    except media.MediaError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, str(exc)) from None
    return VideoRegisteredOut(id=video.id, created=created)


@router.post("/metrics", response_model=MetricsBulkOut)
def update_metrics(body: MetricsBulkIn, db: DbDep) -> MetricsBulkOut:
    updated, missing = media.update_metrics(db, body.items)
    return MetricsBulkOut(updated=updated, missing=missing)
