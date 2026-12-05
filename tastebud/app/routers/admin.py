"""Admin API: /api/v1/admin. Every route here requires the admin role."""

from __future__ import annotations

from collections.abc import Callable
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from fastapi.concurrency import run_in_threadpool

from app.deps import DbDep, SettingsDep, csrf_protect, require_admin
from app.models import Source
from app.schemas.feed import VisibilityIn, VisibilityOut
from app.schemas.media import ImportIn, SourceOut, SourcePatch, WatchIn, WatchPatch
from app.schemas.users import UserCreateIn, UserOut, UserUpdateIn
from app.services import sources, users, visibility
from app.services.importer_client import ImporterClient, ImporterError

# require_admin runs first so guests get 401 and users 403 before any CSRF check.
router = APIRouter(
    prefix="/api/v1/admin",
    tags=["admin"],
    dependencies=[Depends(require_admin), Depends(csrf_protect)],
)


@router.get("/users", response_model=list[UserOut])
def list_users(db: DbDep) -> list[UserOut]:
    return [UserOut.model_validate(u) for u in users.list_users(db)]


@router.post("/users", response_model=UserOut, status_code=status.HTTP_201_CREATED)
def create_user(body: UserCreateIn, db: DbDep, settings: SettingsDep) -> UserOut:
    try:
        user = users.create_user(
            db, username=body.username, password=body.password, role=body.role, settings=settings
        )
    except users.UserExistsError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from None
    except users.UserError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from None
    return UserOut.model_validate(user)


def _importer(request: Request) -> ImporterClient:
    return request.app.state.importer


ImporterDep = Annotated[ImporterClient, Depends(_importer)]


def _importer_call(fn: Callable[[], Any]) -> Any:
    try:
        return fn()
    except ImporterError as exc:
        code = exc.status_code if exc.status_code in (400, 404, 409, 413, 422) else 502
        raise HTTPException(code, f"Importer: {exc.detail}") from None


@router.get("/sources", response_model=list[SourceOut])
def list_sources(db: DbDep) -> list[SourceOut]:
    return [SourceOut.model_validate(s) for s in sources.list_sources(db)]


@router.patch("/sources/{source_id}", response_model=SourceOut)
def update_source(source_id: int, body: SourcePatch, db: DbDep) -> SourceOut:
    """For now: whether the importer fetches from this source through the proxy."""
    source = db.get(Source, source_id)
    if source is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such source.")
    return SourceOut.model_validate(sources.update_source(db, source, use_proxy=body.use_proxy))


@router.get("/importer/status")
def importer_status(importer: ImporterDep) -> Any:
    return _importer_call(importer.status)


@router.post("/import", status_code=status.HTTP_202_ACCEPTED)
def start_import(body: ImportIn, importer: ImporterDep) -> Any:
    """One-off download of a video, channel or playlist URL."""
    return _importer_call(lambda: importer.start_import(body.url, body.limit))


@router.get("/jobs")
def list_jobs(importer: ImporterDep, limit: int = 50) -> Any:
    return _importer_call(lambda: importer.list_jobs(min(max(limit, 1), 500)))


@router.get("/jobs/{job_id}")
def get_job(job_id: int, importer: ImporterDep) -> Any:
    return _importer_call(lambda: importer.get_job(job_id))


@router.get("/watches")
def list_watches(importer: ImporterDep) -> Any:
    """Creator, tag and URL watches, with their next check and last result."""
    return _importer_call(importer.list_watches)


@router.post("/watches", status_code=status.HTTP_201_CREATED)
def create_watch(body: WatchIn, db: DbDep, importer: ImporterDep) -> Any:
    """Watch a creator or tag on a source (URL built from its suffix), or any URL."""
    if body.kind in ("creator", "tag"):
        source = db.get(Source, body.source_id) if body.source_id is not None else None
        if source is None:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "Choose a source.")
        name = (body.name or "").strip().lstrip("@#").strip()
        try:
            url = sources.build_watch_url(source, body.kind, name)
        except sources.SourceError as exc:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from None
        payload: dict[str, Any] = {
            "kind": body.kind,
            "url": url,
            "name": name,
            "platform": source.platform,
            "source_id": source.id,
            "label": sources.watch_label(source, body.kind, name),
            "enabled": body.enabled,
        }
    else:
        if not body.url:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "Enter the URL to watch.")
        source = sources.source_for_url(db, body.url)
        payload = {
            "kind": "url",
            "url": body.url.strip(),
            "platform": source.platform if source else None,
            "source_id": source.id if source else None,
            "enabled": body.enabled,
        }
    return _importer_call(lambda: importer.create_watch(payload))


@router.patch("/watches/{watch_id}")
def update_watch(watch_id: int, body: WatchPatch, importer: ImporterDep) -> Any:
    """Turn a watch on or off, or rename it."""
    return _importer_call(
        lambda: importer.update_watch(watch_id, body.model_dump(exclude_none=True))
    )


@router.delete("/watches/{watch_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_watch(watch_id: int, importer: ImporterDep) -> Response:
    _importer_call(lambda: importer.delete_watch(watch_id))
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/watches/{watch_id}/check", status_code=status.HTTP_202_ACCEPTED)
def check_watch(watch_id: int, importer: ImporterDep) -> Any:
    """Check now (doesn't change the rest of today's schedule)."""
    return _importer_call(lambda: importer.check_watch(watch_id))


@router.get("/schedule")
def get_schedule(importer: ImporterDep) -> Any:
    """Today's planned checks (Australia/Sydney) and sources cooling down after a rate limit."""
    return _importer_call(importer.schedule)


@router.delete("/cooldowns/{source_key}", status_code=status.HTTP_204_NO_CONTENT)
def reset_cooldown(source_key: str, importer: ImporterDep) -> Response:
    """Reset a source's rate limiter so its watches can be checked again now."""
    _importer_call(lambda: importer.reset_cooldown(source_key))
    return Response(status_code=status.HTTP_204_NO_CONTENT)


MAX_PLUGIN_BYTES = 20 * 1024 * 1024


@router.get("/plugins")
def list_plugins(importer: ImporterDep) -> Any:
    """yt-dlp plugins: the folder, what loaded, load errors and the PyPI install."""
    return _importer_call(importer.list_plugins)


@router.post("/plugins", status_code=status.HTTP_201_CREATED)
async def upload_plugin(
    request: Request, importer: ImporterDep, name: str = Query(min_length=1, max_length=255)
) -> Any:
    """Upload a plugin zip (the request body). The importer restarts to load it."""
    data = bytearray()
    async for chunk in request.stream():
        data.extend(chunk)
        if len(data) > MAX_PLUGIN_BYTES:
            raise HTTPException(
                status.HTTP_413_CONTENT_TOO_LARGE, "Plugin zips can be at most 20 MB."
            )
    body = bytes(data)
    return await run_in_threadpool(_importer_call, lambda: importer.upload_plugin(name, body))


@router.delete("/plugins/{name}", status_code=status.HTTP_204_NO_CONTENT)
def delete_plugin(name: str, importer: ImporterDep) -> Response:
    _importer_call(lambda: importer.delete_plugin(name))
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/plugins/reload", status_code=status.HTTP_202_ACCEPTED)
def reload_plugins(importer: ImporterDep) -> Any:
    """Restart the importer to load plugins (once it isn't busy)."""
    return _importer_call(importer.reload_plugins)


@router.patch("/users/{user_id}", response_model=UserOut)
def update_user(user_id: int, body: UserUpdateIn, db: DbDep, settings: SettingsDep) -> UserOut:
    user = users.get_user(db, user_id)
    if user is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "User not found.")
    try:
        users.update_user(
            db,
            user,
            settings=settings,
            role=body.role,
            is_active=body.is_active,
            password=body.password,
        )
    except users.UserError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from None
    return UserOut.model_validate(user)


@router.get("/visibility", response_model=list[VisibilityOut])
def list_visibility(db: DbDep) -> list[VisibilityOut]:
    """Guests first, then every user, with the sources each can see."""
    return [
        VisibilityOut.build(
            visibility.subject_for(user),
            user.id if user else None,
            user.username if user else None,
            rule,
        )
        for user, rule in visibility.all_rules(db, users.list_users(db))
    ]


def _set_visibility(db: DbDep, user: Any, body: VisibilityIn) -> VisibilityOut:
    try:
        rule = visibility.set_rule(db, user, body.mode, body.source_ids)
    except visibility.VisibilityError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from None
    return VisibilityOut.build(
        visibility.subject_for(user),
        user.id if user else None,
        user.username if user else None,
        rule,
    )


@router.put("/visibility/guest", response_model=VisibilityOut)
def set_guest_visibility(body: VisibilityIn, db: DbDep) -> VisibilityOut:
    return _set_visibility(db, None, body)


@router.put("/visibility/users/{user_id}", response_model=VisibilityOut)
def set_user_visibility(user_id: int, body: VisibilityIn, db: DbDep) -> VisibilityOut:
    user = users.get_user(db, user_id)
    if user is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "User not found.")
    return _set_visibility(db, user, body)
