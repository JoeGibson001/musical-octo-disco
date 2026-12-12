"""Internal API for the importer: /internal. Bearer token (IMPORTER_TOKEN) only.

Requests that came through a reverse proxy get 404 (see deps.require_importer_token).
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status

from app.deps import DbDep, SettingsDep, require_importer_token
from app.schemas.media import (
    CreatorAvatarIn,
    CreatorAvatarOut,
    FingerprintsIn,
    MetricsBulkIn,
    MetricsBulkOut,
    OriginsIn,
    SourceOut,
    ThumbsIn,
    ThumbsOut,
    VideoIn,
    VideoRegisteredOut,
)
from app.schemas.picks import (
    PickIn,
    PickRegisteredOut,
    PresentIn,
    PresentOut,
    SourceCredentialsOut,
)
from app.schemas.recipes import RecipeIn, RecipeMetricsBulkIn, RecipeRegisteredOut
from app.services import jellyfin_source, media, picks, recipes, sources

router = APIRouter(
    prefix="/internal", tags=["internal"], dependencies=[Depends(require_importer_token)]
)


@router.get("/ping")
def ping() -> dict[str, str]:
    """Lets the importer check that it can reach tastebud and its token works."""
    return {"status": "ok"}


@router.get("/sources", response_model=list[SourceOut])
def list_sources(db: DbDep) -> list[SourceOut]:
    """The importer asks before each job whether that source goes through the proxy."""
    return [SourceOut.model_validate(s) for s in sources.list_sources(db)]


@router.get("/sources/{platform}/credentials", response_model=SourceCredentialsOut)
def source_credentials(platform: str, db: DbDep, settings: SettingsDep) -> SourceCredentialsOut:
    """A Jellyfin server's URL and API key, for a sync (CLAUDE.md section 22)."""
    source = sources.get_source_by_platform(db, platform)
    if source is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such source.")
    return SourceCredentialsOut(
        platform=source.platform,
        base_url=source.base_url,
        link_url=source.link_url or source.base_url,
        api_key=jellyfin_source.api_key_for(source, settings),
        use_proxy=source.use_proxy,
    )


@router.post("/picks", response_model=PickRegisteredOut)
def register_pick(body: PickIn, db: DbDep) -> PickRegisteredOut:
    """A movie or series (Jellyfin) or a date idea. Idempotent on platform + external_id."""
    try:
        pick, created = picks.register_pick(db, body)
    except media.MediaError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, str(exc)) from None
    return PickRegisteredOut(id=pick.id, created=created)


@router.post("/picks/present", response_model=PresentOut)
def picks_present(body: PresentIn, db: DbDep) -> PresentOut:
    """Everything a full Jellyfin sync found: the rest of that server's picks go."""
    gone, back = picks.mark_present(db, body.platform, body.external_ids)
    return PresentOut(gone=gone, back=back)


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


@router.post("/creators/avatar", response_model=CreatorAvatarOut)
def set_creator_avatar(body: CreatorAvatarIn, db: DbDep) -> CreatorAvatarOut:
    """A profile picture for a creator registered earlier (videos imported before it existed)."""
    try:
        updated = media.set_creator_avatar(db, body.platform, body.creator)
    except media.MediaError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, str(exc)) from None
    return CreatorAvatarOut(updated=updated)


@router.post("/thumbs", response_model=ThumbsOut)
def set_thumbs(body: ThumbsIn, db: DbDep) -> ThumbsOut:
    """Fill in thumbnails for videos that have none. Never replaces an existing one."""
    try:
        updated = media.fill_missing_thumbs(db, body.items)
    except media.MediaError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, str(exc)) from None
    return ThumbsOut(updated=updated)


@router.post("/fingerprints", response_model=ThumbsOut)
def set_fingerprints(body: FingerprintsIn, db: DbDep) -> ThumbsOut:
    """Fingerprints (for spotting reposts) of videos registered before the importer
    sent them with each one."""
    return ThumbsOut(updated=media.fill_fingerprints(db, body.items))


@router.post("/origins", response_model=ThumbsOut)
def set_origins(body: OriginsIn, db: DbDep) -> ThumbsOut:
    """Which job found videos registered earlier. Only fills in videos with none."""
    return ThumbsOut(updated=media.fill_found_by(db, body.items))


@router.post("/recipes", response_model=RecipeRegisteredOut)
def register_recipe(body: RecipeIn, db: DbDep) -> RecipeRegisteredOut:
    """A scraped recipe (CLAUDE.md section 17). Idempotent on platform + external_id."""
    try:
        recipe, created = recipes.register_recipe(db, body)
    except media.MediaError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, str(exc)) from None
    return RecipeRegisteredOut(id=recipe.id, created=created)


@router.post("/recipes/metrics", response_model=MetricsBulkOut)
def update_recipe_metrics(body: RecipeMetricsBulkIn, db: DbDep) -> MetricsBulkOut:
    """Fresh ratings and comment counts for recipes registered earlier."""
    updated, missing = recipes.update_metrics(db, body.items)
    return MetricsBulkOut(updated=updated, missing=missing)
