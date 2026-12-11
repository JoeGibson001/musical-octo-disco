"""Importer API: /api. Bearer token (IMPORTER_API_TOKEN) only."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, ConfigDict, Field

from app.deps import DbDep, SettingsDep, require_api_token
from app.models import Job, ScheduleSlot, Watch
from app.services import claude_budget, jobs, netguard, plugins, removal, schedule, tools, watches
from app.services.pick_jobs import monthly_cap

router = APIRouter(prefix="/api", tags=["api"], dependencies=[Depends(require_api_token)])


class ImportIn(BaseModel):
    url: str = Field(min_length=8, max_length=2048, pattern=r"^https?://")
    limit: int | None = Field(default=None, ge=1, le=5000)
    # "recipe" for a recipe website (tastebud knows from the source's kind).
    # "jellyfin": sync a Jellyfin server's movies and series (url = the server).
    media: Literal["video", "recipe", "jellyfin"] = "video"
    platform: str | None = Field(default=None, max_length=64, pattern=r"^[a-z0-9_]+$")
    # Why: a link imported from the request panel, "Fetch more", a follow, obsession
    # mode, or a Jellyfin "Sync now".
    origin: Literal["import", "fetch", "follow", "obsession", "sync"] = "import"
    # The tastebud username that asked for it.
    requested_by: str | None = Field(default=None, max_length=64)


class JobOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    kind: str
    media: str
    url: str
    max_items: int | None
    watch_id: int | None
    origin: str | None = None
    requested_by: str | None = None
    status: str
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    found: int
    new: int
    skipped: int
    failed: int
    metrics_updated: int
    error: str | None


class JobDetailOut(JobOut):
    log: str


@router.get("/status")
def get_status(settings: SettingsDep, db: DbDep) -> dict[str, object]:
    """Versions of the importer and the tools it uses, and its network settings."""
    guard = netguard.active()
    return {
        "version": settings.version,
        "yt_dlp": tools.ytdlp_version(),
        "ffmpeg": tools.ffmpeg_version(),
        "deno": tools.deno_version(),
        "proxy": netguard.redact(settings.proxy_url) or None,
        "dns": "DNS over HTTPS" if guard else "system",
        "doh_urls": list(guard.resolver.urls) if guard else [],
        "blocked_connections": guard.blocked if guard else 0,
        # Date idea research (CLAUDE.md section 22): ready once ANTHROPIC_API_KEY is set.
        "claude": {
            "ready": bool(settings.anthropic_api_key),
            "model": settings.claude_model,
            "spent_month": claude_budget.month_spend(db),
            "typical_run": claude_budget.typical_run(db),
            "cap": settings.claude_monthly_cap,
        },
    }


@router.post("/import", response_model=JobOut, status_code=status.HTTP_202_ACCEPTED)
def start_import(body: ImportIn, request: Request, db: DbDep) -> JobOut:
    """One-off download of a single video, channel or playlist."""
    job = jobs.create_import_job(
        db,
        body.url,
        body.limit,
        body.media,
        body.platform,
        origin=body.origin,
        requested_by=body.requested_by,
    )
    request.app.state.runner.submit(job.id)
    return JobOut.model_validate(job)


class ResearchIn(BaseModel):
    """Research date ideas for a place (and dates, for a trip) with the Claude API."""

    platform: str = Field(default="dateideas", max_length=64, pattern=r"^[a-z0-9_]+$")
    area_key: str = Field(min_length=2, max_length=200)
    place: str = Field(min_length=2, max_length=200)
    starts_on: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    ends_on: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    count: int = Field(default=20, ge=1, le=40)
    avoid: list[str] = Field(default=[], max_length=500)
    today: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    requested_by: str | None = Field(default=None, max_length=64)
    # US$ a month (tastebud's admin setting); None: the importer's CLAUDE_MONTHLY_CAP.
    monthly_cap: float | None = Field(default=None, ge=0, le=10000)


@router.post("/research", response_model=JobOut, status_code=status.HTTP_202_ACCEPTED)
def start_research(body: ResearchIn, request: Request, db: DbDep) -> JobOut:
    params = body.model_dump()
    try:
        claude_budget.check(db, monthly_cap(params, request.app.state.settings))
    except claude_budget.BudgetError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from None
    job = jobs.create_research_job(db, params)
    request.app.state.runner.submit(job.id)
    return JobOut.model_validate(job)


@router.get("/jobs", response_model=list[JobOut])
def list_jobs(db: DbDep, limit: int = 50) -> list[JobOut]:
    return [JobOut.model_validate(j) for j in jobs.list_jobs(db, min(max(limit, 1), 500))]


@router.get("/jobs/{job_id}", response_model=JobDetailOut)
def get_job(job_id: int, db: DbDep) -> JobDetailOut:
    job = db.get(Job, job_id)
    if job is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Job not found.")
    return JobDetailOut.model_validate(job)


# --- watches -------------------------------------------------------------------------------


class WatchIn(BaseModel):
    kind: Literal["creator", "tag", "url"]
    media: Literal["video", "recipe", "jellyfin"] = "video"
    url: str = Field(min_length=8, max_length=2048, pattern=r"^https?://")
    name: str | None = Field(default=None, max_length=255)
    platform: str | None = Field(default=None, max_length=64)
    source_id: int | None = None
    label: str | None = Field(default=None, max_length=255)
    enabled: bool = True
    # "follow": made because someone followed the creator in tastebud.
    origin: Literal["watch", "follow"] = "watch"


class WatchPatch(BaseModel):
    enabled: bool | None = None
    label: str | None = Field(default=None, max_length=255)
    url: str | None = Field(default=None, min_length=8, max_length=2048, pattern=r"^https?://")
    # With url: the source it belongs to (both may be null for an unknown site).
    platform: str | None = Field(default=None, max_length=64)
    source_id: int | None = None
    # With url: "recipe" when the new URL is on a recipe website.
    media: Literal["video", "recipe", "jellyfin"] | None = None


class WatchOut(BaseModel):
    id: int
    kind: str
    media: str
    url: str
    name: str | None
    platform: str | None
    source_id: int | None
    source_key: str
    label: str
    enabled: bool
    created_at: datetime
    initial_done: bool
    last_checked_at: datetime | None
    last_status: str | None
    last_error: str | None
    last_found: int
    last_new: int
    last_job_id: int | None
    total_new: int
    next_run_at: datetime | None
    checking: bool
    origin: str = "watch"
    cooldown_until: datetime | None


def _watch_out(db: DbDep, watch: Watch) -> WatchOut:
    key = watches.source_key(watch)
    slot = watches.pending_slot(db, watch.id)
    cooldown = watches.cooldown_for(db, key)
    return WatchOut(
        id=watch.id,
        kind=watch.kind,
        media=watch.media,
        url=watch.url,
        name=watch.name,
        platform=watch.platform,
        source_id=watch.source_id,
        source_key=key,
        label=watch.label,
        enabled=watch.enabled,
        created_at=watch.created_at,
        initial_done=watch.initial_done,
        last_checked_at=watch.last_checked_at,
        last_status=watch.last_status,
        last_error=watch.last_error,
        last_found=watch.last_found,
        last_new=watch.last_new,
        last_job_id=watch.last_job_id,
        total_new=watch.total_new,
        next_run_at=slot.run_at if slot else None,
        checking=watches.active_job(db, watch.id) is not None,
        origin=watch.origin,
        cooldown_until=cooldown.until if cooldown else None,
    )


def _get_watch(db: DbDep, watch_id: int) -> Watch:
    try:
        return watches.get_watch(db, watch_id)
    except watches.WatchNotFoundError:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Watch not found.") from None


@router.get("/watches", response_model=list[WatchOut])
def list_watches(db: DbDep, settings: SettingsDep) -> list[WatchOut]:
    schedule.ensure_today(db, settings)
    return [_watch_out(db, w) for w in watches.list_watches(db)]


@router.post("/watches", response_model=WatchOut, status_code=status.HTTP_201_CREATED)
def create_watch(body: WatchIn, db: DbDep, settings: SettingsDep) -> WatchOut:
    """Add a watch. If enabled, it goes into the largest gap left in today's schedule."""
    try:
        watch = watches.create_watch(
            db,
            kind=body.kind,
            url=body.url,
            name=body.name,
            platform=body.platform,
            source_id=body.source_id,
            label=body.label,
            enabled=body.enabled,
            media=body.media,
            origin=body.origin,
        )
    except watches.WatchError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from None
    schedule.add_to_today(db, settings, watch)
    return _watch_out(db, watch)


@router.patch("/watches/{watch_id}", response_model=WatchOut)
def update_watch(watch_id: int, body: WatchPatch, db: DbDep, settings: SettingsDep) -> WatchOut:
    """Turn a watch on (it joins today's schedule) or off (its planned checks go),
    rename it, or change its URL."""
    watch = _get_watch(db, watch_id)
    given = body.model_fields_set
    source = (body.platform, body.source_id) if {"platform", "source_id"} & given else None
    try:
        watches.update_watch(
            db,
            watch,
            enabled=body.enabled,
            label=body.label,
            url=body.url,
            source=source,
            media=body.media,
        )
    except watches.WatchError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from None
    if body.enabled is True:
        schedule.add_to_today(db, settings, watch)
    elif body.enabled is False:
        schedule.remove_pending(db, watch.id)
    return _watch_out(db, watch)


@router.delete("/watches/{watch_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_watch(watch_id: int, db: DbDep) -> Response:
    """Stop watching. Videos it already imported stay."""
    watches.delete_watch(db, _get_watch(db, watch_id))
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/watches/{watch_id}/check", response_model=JobOut, status_code=status.HTTP_202_ACCEPTED
)
def check_watch(watch_id: int, request: Request, db: DbDep, settings: SettingsDep) -> JobOut:
    """Check now. Doesn't change the rest of the schedule."""
    watch = _get_watch(db, watch_id)
    cooldown = watches.cooldown_for(db, watches.source_key(watch))
    if cooldown is not None:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"{cooldown.source_key} is cooling down after a rate limit until "
            f"{cooldown.until.isoformat() if cooldown.until else 'later'}.",
        )
    try:
        job = watches.create_watch_job(db, watch, settings)
    except watches.WatchBusyError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from None
    request.app.state.runner.submit(job.id)
    return JobOut.model_validate(job)


class SlotOut(BaseModel):
    watch_id: int
    label: str
    kind: str | None
    run_at: datetime
    status: str
    job_id: int | None
    note: str | None


class CooldownOut(BaseModel):
    source_key: str
    strikes: int
    until: datetime | None
    reason: str | None


class ScheduleOut(BaseModel):
    day: str
    timezone: str
    slots: list[SlotOut]
    cooldowns: list[CooldownOut]


def _slot_out(slot: ScheduleSlot, watch: Watch | None) -> SlotOut:
    return SlotOut(
        watch_id=slot.watch_id,
        label=watch.label if watch else f"Watch {slot.watch_id}",
        kind=watch.kind if watch else None,
        run_at=slot.run_at,
        status=slot.status,
        job_id=slot.job_id,
        note=slot.note,
    )


@router.delete("/cooldowns/{source_key}", status_code=status.HTTP_204_NO_CONTENT)
def reset_cooldown(source_key: str, db: DbDep) -> Response:
    """Reset a source's rate limiter: its watches can be checked again straight away, and
    the next rate limit starts from the base cooldown. Checks skipped today stay skipped
    (use Check now), so the site isn't hit with all of them at once."""
    if not watches.reset_cooldown(db, source_key):
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"{source_key} isn't cooling down.")
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/schedule", response_model=ScheduleOut)
def get_schedule(db: DbDep, settings: SettingsDep) -> ScheduleOut:
    """Today's checks in order (Australia/Sydney day), and sources cooling down."""
    view = schedule.today(db, settings)
    return ScheduleOut(
        day=view.day,
        timezone=settings.timezone,
        slots=[_slot_out(slot, watch) for slot, watch in view.slots],
        cooldowns=[
            CooldownOut(source_key=c.source_key, strikes=c.strikes, until=c.until, reason=c.reason)
            for c in watches.active_cooldowns(db)
        ],
    )


# --- yt-dlp plugins ---------------------------------------------------------------------------


class LoadedClassOut(BaseModel):
    name: str
    kind: str
    plugin: str
    replaces: str = ""  # an override plugin: the built-in extractor it replaces
    active: bool = True  # whether yt-dlp actually uses the override for links


class PluginOut(BaseModel):
    name: str
    kind: str
    valid: bool
    files: list[str]
    modified_at: datetime
    loaded: list[LoadedClassOut]


class PluginsOut(BaseModel):
    folder: str
    plugins: list[PluginOut]
    # Classes that came from PyPI packages (EXTRA_PIP_PACKAGES) rather than the folder.
    from_pypi: list[LoadedClassOut]
    errors: list[str]
    loaded_at: datetime | None
    restart_pending: bool
    pip: dict[str, object] | None
    extra_pip_packages: str


def _plugins_out(request: Request, settings: SettingsDep) -> PluginsOut:
    report: plugins.LoadReport = request.app.state.plugin_report

    def out(c: plugins.LoadedClass) -> LoadedClassOut:
        return LoadedClassOut(
            name=c.name, kind=c.kind, plugin=c.plugin, replaces=c.replaces, active=c.active
        )

    return PluginsOut(
        folder=str(settings.plugin_dir),
        plugins=[
            PluginOut(
                name=p.name,
                kind=p.kind,
                valid=p.valid,
                files=p.files,
                modified_at=p.modified_at,
                loaded=[out(c) for c in p.classes],
            )
            for p in plugins.installed(settings, report)
        ],
        from_pypi=[out(c) for c in report.classes if c.plugin == "PyPI"],
        errors=report.errors,
        loaded_at=report.loaded_at,
        restart_pending=request.app.state.runner.restart_pending,
        pip=plugins.pip_status(settings) if settings.extra_pip_packages else None,
        extra_pip_packages=settings.extra_pip_packages,
    )


@router.get("/plugins", response_model=PluginsOut)
def list_plugins(request: Request, settings: SettingsDep) -> PluginsOut:
    """Plugins in the folder, what loaded from each, load errors and the PyPI install."""
    return _plugins_out(request, settings)


@router.post("/plugins", response_model=PluginsOut, status_code=status.HTTP_201_CREATED)
async def upload_plugin(
    request: Request, settings: SettingsDep, name: str = Query(min_length=1, max_length=255)
) -> PluginsOut:
    """Upload a plugin zip (the request body). The importer restarts to load it."""
    data = bytearray()
    async for chunk in request.stream():
        data.extend(chunk)
        if len(data) > plugins.MAX_ZIP_BYTES:
            raise HTTPException(status.HTTP_413_CONTENT_TOO_LARGE, "The zip is too big.")
    try:
        await run_in_threadpool(plugins.install_zip, settings, name, bytes(data))
    except plugins.PluginError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from None
    request.app.state.runner.request_restart()
    return _plugins_out(request, settings)


@router.delete("/plugins/{name}", status_code=status.HTTP_204_NO_CONTENT)
def delete_plugin(name: str, request: Request, settings: SettingsDep) -> Response:
    """Remove a plugin folder or zip. The importer restarts so yt-dlp forgets it."""
    try:
        plugins.remove(settings, name)
    except plugins.PluginNotFoundError:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such plugin.") from None
    request.app.state.runner.request_restart()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/plugins/reload", status_code=status.HTTP_202_ACCEPTED)
def reload_plugins(request: Request) -> dict[str, bool]:
    """Restart the importer to load plugins (e.g. ones copied into the folder by hand),
    once the jobs already queued have run."""
    request.app.state.runner.request_restart()
    return {"restart_pending": True}


# --- deleting videos ------------------------------------------------------------------------


@router.delete("/videos/{platform}/{external_id}")
def delete_video(
    platform: str, external_id: str, db: DbDep, settings: SettingsDep
) -> dict[str, list[str]]:
    """Delete a video's files (tastebud's admin deleted it). Its download record stays,
    marked deleted, so it's never fetched again."""
    try:
        removed = removal.delete_video(db, settings, platform, external_id)
    except removal.RemovalError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from None
    return {"removed": removed}
