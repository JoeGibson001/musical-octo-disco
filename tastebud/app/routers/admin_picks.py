"""Admin for picks (CLAUDE.md section 22): Jellyfin syncs and date idea research.
Plain admins manage all of it (Joe, 11 Dec 2026), not only super admins."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import func, select

from app.config import Settings
from app.deps import (
    AdminDep,
    DbDep,
    ImporterDep,
    SettingsDep,
    csrf_protect,
    importer_call,
    require_admin,
)
from app.models import DateArea, Pick, Source
from app.schemas.picks import (
    AreaOut,
    DatesAdminOut,
    ResearchRunOut,
    ResearchSettingsIO,
    ResearchSpendOut,
)
from app.services import date_ideas, jellyfin_source, picks, scope
from app.services.importer_client import ImporterError

router = APIRouter(
    prefix="/api/v1/admin",
    tags=["admin"],
    dependencies=[Depends(require_admin), Depends(csrf_protect)],
)


def _watch_source(db: DbDep, actor: Any, source_id: int, settings: Settings) -> Source:
    source = db.get(Source, source_id)
    if source is None or not scope.allows(scope.rule(db, actor), source.id):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such source.")
    if source.kind != "watch":
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Only Movies and TV sources sync.")
    if not jellyfin_source.api_key_for(source, settings):
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST, "No Jellyfin API key yet (JELLYFIN_API_KEY in .env)."
        )
    return source


@router.post("/sources/{source_id}/sync")
def sync_source(
    source_id: int, db: DbDep, actor: AdminDep, importer: ImporterDep, settings: SettingsDep
) -> Any:
    """Sync a Jellyfin server now, and make sure a daily sync (an importer watch) exists."""
    source = _watch_source(db, actor, source_id, settings)
    watch = importer_call(lambda: jellyfin_source.ensure_watch(importer, source))
    job = importer_call(
        lambda: importer.start_sync(source.base_url, source.platform, actor.username)
    )
    return {"job_id": job.get("id"), "watch_id": watch.get("id")}


# --- date ideas --------------------------------------------------------------------------------


def _dates_out(db: DbDep, importer: ImporterDep) -> DatesAdminOut:
    spend = None
    try:
        claude = importer.status().get("claude", {})
        claude_ready = bool(claude.get("ready"))
        if "spent_month" in claude:
            spend = ResearchSpendOut(
                spent=claude["spent_month"], typical_run=claude.get("typical_run", 0)
            )
    except (ImporterError, AttributeError):
        claude_ready = None
    counts = dict(
        db.execute(
            select(Pick.area_id, func.count())
            .where(Pick.kind == "date", Pick.status == "ready")
            .group_by(Pick.area_id)
        )
        .tuples()
        .all()
    )
    areas = [
        AreaOut.build(area, homes, trips, counts.get(area.id, 0))
        for area, homes, trips in date_ideas.areas_in_use(db)
    ]
    runs = [
        ResearchRunOut(
            id=row.id,
            place=area.label if area else None,
            reason=row.reason,
            job_id=row.job_id,
            error=row.error,
            requested_at=row.requested_at,
        )
        for row, area in date_ideas.recent_runs(db)
    ]
    settings = date_ideas.settings_dict(date_ideas.get_settings(db))
    return DatesAdminOut(
        settings=ResearchSettingsIO(**settings),  # type: ignore[arg-type]
        claude_ready=claude_ready,
        spend=spend,
        areas=areas,
        runs=runs,
    )


@router.get("/dates", response_model=DatesAdminOut)
def get_dates(db: DbDep, _: AdminDep, importer: ImporterDep) -> DatesAdminOut:
    """Date idea research: settings, areas in use, recent runs, and whether the importer
    has a Claude API key."""
    return _dates_out(db, importer)


@router.put("/dates/settings", response_model=DatesAdminOut)
def set_dates_settings(
    body: ResearchSettingsIO, db: DbDep, _: AdminDep, importer: ImporterDep
) -> DatesAdminOut:
    try:
        date_ideas.save_settings(db, **body.model_dump())
    except picks.PickError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from None
    return _dates_out(db, importer)


@router.post("/dates/areas/{area_id}/research", response_model=DatesAdminOut)
def research_area(area_id: int, db: DbDep, actor: AdminDep, importer: ImporterDep) -> DatesAdminOut:
    """Research more ideas for an area now."""
    area = db.get(DateArea, area_id)
    if area is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such area.")
    row = date_ideas.run_now(db, importer, area, actor)
    if row.error:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, row.error)
    return _dates_out(db, importer)
