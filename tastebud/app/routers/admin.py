"""Admin API: /api/v1/admin. Every route here requires the admin role."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from fastapi.concurrency import run_in_threadpool

from app.deps import (
    DbDep,
    ImporterDep,
    SettingsDep,
    csrf_protect,
    importer_call,
    require_admin,
)
from app.models import SUBJECT_NEW_USERS, Source
from app.schemas.feed import VisibilityIn, VisibilityOut
from app.schemas.media import SourceIn, SourceOut, SourcePatch
from app.schemas.users import UserCreateIn, UserOut, UserUpdateIn
from app.services import sources, users, visibility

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


@router.get("/sources", response_model=list[SourceOut])
def list_sources(db: DbDep) -> list[SourceOut]:
    return [SourceOut.model_validate(s) for s in sources.list_sources(db)]


@router.post("/sources", response_model=SourceOut, status_code=status.HTTP_201_CREATED)
def create_source(body: SourceIn, db: DbDep) -> SourceOut:
    try:
        return SourceOut.model_validate(sources.create_source(db, **body.model_dump()))
    except sources.SourceError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from None


@router.patch("/sources/{source_id}", response_model=SourceOut)
def update_source(source_id: int, body: SourcePatch, db: DbDep) -> SourceOut:
    """Name, base URL, creator and tag URL suffixes, enabled, and proxy or direct."""
    source = db.get(Source, source_id)
    if source is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such source.")
    try:
        updated = sources.update_source(db, source, **body.model_dump())
    except sources.SourceError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from None
    return SourceOut.model_validate(updated)


@router.get("/importer/status")
def importer_status(importer: ImporterDep) -> Any:
    return importer_call(importer.status)


@router.get("/schedule")
def get_schedule(importer: ImporterDep) -> Any:
    """Today's planned checks (Australia/Sydney) and sources cooling down after a rate limit."""
    return importer_call(importer.schedule)


@router.delete("/cooldowns/{source_key}", status_code=status.HTTP_204_NO_CONTENT)
def reset_cooldown(source_key: str, importer: ImporterDep) -> Response:
    """Reset a source's rate limiter so its watches can be checked again now."""
    importer_call(lambda: importer.reset_cooldown(source_key))
    return Response(status_code=status.HTTP_204_NO_CONTENT)


MAX_PLUGIN_BYTES = 20 * 1024 * 1024


@router.get("/plugins")
def list_plugins(importer: ImporterDep) -> Any:
    """yt-dlp plugins: the folder, what loaded, load errors and the PyPI install."""
    return importer_call(importer.list_plugins)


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
    return await run_in_threadpool(importer_call, lambda: importer.upload_plugin(name, body))


@router.delete("/plugins/{name}", status_code=status.HTTP_204_NO_CONTENT)
def delete_plugin(name: str, importer: ImporterDep) -> Response:
    importer_call(lambda: importer.delete_plugin(name))
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/plugins/reload", status_code=status.HTTP_202_ACCEPTED)
def reload_plugins(importer: ImporterDep) -> Any:
    """Restart the importer to load plugins (once it isn't busy)."""
    return importer_call(importer.reload_plugins)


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
    """Guests first, then the new-user default (subject 'new_users'), then every user,
    with the sources each can see and whether they get videos."""
    rows = [
        VisibilityOut.build(
            visibility.subject_for(user),
            user.id if user else None,
            user.username if user else None,
            rule,
        )
        for user, rule in visibility.all_rules(db, users.list_users(db))
    ]
    new_users = VisibilityOut.build(SUBJECT_NEW_USERS, None, None, visibility.new_user_rule(db))
    return [rows[0], new_users, *rows[1:]]


@router.put("/visibility/new-users", response_model=VisibilityOut)
def set_new_user_visibility(body: VisibilityIn, db: DbDep) -> VisibilityOut:
    """What accounts created from now on start with. Existing users keep theirs."""
    try:
        rule = visibility.set_new_user_rule(db, body.mode, body.source_ids, body.videos)
    except visibility.VisibilityError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from None
    return VisibilityOut.build(SUBJECT_NEW_USERS, None, None, rule)


def _set_visibility(db: DbDep, user: Any, body: VisibilityIn) -> VisibilityOut:
    try:
        rule = visibility.set_rule(db, user, body.mode, body.source_ids, body.videos)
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
