"""Admin API: /api/v1/admin. Every route here requires an admin (either tier).

Super admins see everything. Limited admins (role 'admin') see only the sources their
own visibility allows (CLAUDE.md section 7): see services/scope.py.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from fastapi.concurrency import run_in_threadpool

from app.deps import (
    AdminDep,
    DbDep,
    ImporterDep,
    SettingsDep,
    SuperAdminDep,
    csrf_protect,
    importer_call,
    require_admin,
)
from app.models import SUBJECT_GUEST, SUBJECT_NEW_USERS, Source, User
from app.schemas.experiments import RestMessageIn, RestMessageOut, RestMessagePatch
from app.schemas.feed import VisibilityIn, VisibilityOut
from app.schemas.media import SourceIn, SourceOut, SourcePatch, StorageOut
from app.schemas.users import UserCreateIn, UserObsessionOut, UserOut, UserUpdateIn
from app.services import experiments, scope, sources, storage, users, visibility

# require_admin runs first so guests get 401 and users 403 before any CSRF check.
router = APIRouter(
    prefix="/api/v1/admin",
    tags=["admin"],
    dependencies=[Depends(require_admin), Depends(csrf_protect)],
)


def _forbidden(exc: Exception | str) -> HTTPException:
    return HTTPException(status.HTTP_403_FORBIDDEN, str(exc))


def _user_out(db: DbDep, actor: User, user: User) -> UserOut:
    out = UserOut.model_validate(user)
    out.can_manage = scope.can_manage(db, actor, user)
    obsession = experiments.obsession_for(db, user)
    if obsession is not None:
        creator = obsession.creator
        out.obsession = UserObsessionOut(
            creator_id=creator.id,
            name=creator.handle or creator.name,
            until=obsession.until,
        )
    return out


@router.get("/users", response_model=list[UserOut])
def list_users(db: DbDep, actor: AdminDep) -> list[UserOut]:
    return [_user_out(db, actor, u) for u in users.list_users(db)]


@router.post("/users", response_model=UserOut, status_code=status.HTTP_201_CREATED)
def create_user(body: UserCreateIn, db: DbDep, actor: AdminDep, settings: SettingsDep) -> UserOut:
    """New accounts start with the new-user settings; a limited admin's new accounts
    see no more than they do."""
    try:
        scope.check_role(actor, body.role)
    except scope.ScopeError as exc:
        raise _forbidden(exc) from None
    try:
        user = users.create_user(
            db, username=body.username, password=body.password, role=body.role, settings=settings
        )
    except users.UserExistsError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from None
    except users.UserError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from None
    scope.clip_new_account(db, actor, user)
    return _user_out(db, actor, user)


SUPER_ONLY_SOURCE_FIELDS = ("base_url", "use_proxy")


@router.get("/sources", response_model=list[SourceOut])
def list_sources(db: DbDep, actor: AdminDep) -> list[SourceOut]:
    allowed = scope.rule(db, actor)
    return [
        SourceOut.model_validate(s) for s in sources.list_sources(db) if scope.allows(allowed, s.id)
    ]


# Sources plain admins add and fully manage (CLAUDE.md section 22): Jellyfin servers.
ADMIN_SOURCE_KINDS = ("watch", "date")


@router.post("/sources", response_model=SourceOut, status_code=status.HTTP_201_CREATED)
def create_source(body: SourceIn, db: DbDep, actor: AdminDep) -> SourceOut:
    """Super admins add any source; admins add Movies and TV (Jellyfin) sources, which
    are added to what they can see themselves."""
    if not actor.is_super_admin and body.kind not in ADMIN_SOURCE_KINDS:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only a super admin can add that.")
    try:
        source = sources.create_source(db, **body.model_dump())
    except sources.SourceError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from None
    if not actor.is_super_admin:
        scope.grant_source(db, actor, source.id)
    return SourceOut.model_validate(source)


@router.patch("/sources/{source_id}", response_model=SourceOut)
def update_source(source_id: int, body: SourcePatch, db: DbDep, actor: AdminDep) -> SourceOut:
    """Name, base URL, creator and tag URL suffixes, enabled, and proxy or direct."""
    source = db.get(Source, source_id)
    if source is None or not scope.allows(scope.rule(db, actor), source.id):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such source.")
    if not actor.is_super_admin and source.kind not in ADMIN_SOURCE_KINDS:
        # Where the importer connects, and whether through the proxy: super admins only
        # (admins manage Jellyfin and date idea sources fully).
        for key in SUPER_ONLY_SOURCE_FIELDS:
            value = getattr(body, key)
            current = getattr(source, key)
            if isinstance(value, str):
                value, current = value.strip().rstrip("/"), (current or "").rstrip("/")
            if value is not None and value != current:
                raise HTTPException(
                    status.HTTP_403_FORBIDDEN, "Only a super admin can change that."
                )
    try:
        updated = sources.update_source(db, source, **body.model_dump())
    except sources.SourceError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from None
    return SourceOut.model_validate(updated)


@router.get("/importer/status")
def importer_status(importer: ImporterDep, _: SuperAdminDep) -> Any:
    return importer_call(importer.status)


@router.get("/storage", response_model=StorageOut)
def get_storage(settings: SettingsDep, _: SuperAdminDep) -> StorageOut:
    """How much space Tastebud's media and data take, and what's free on their disks."""
    url = settings.database_url
    database = Path(url.removeprefix("sqlite:///")) if url.startswith("sqlite:///") else None
    found = storage.storage(settings.media_dir, settings.data_dir, database)
    return StorageOut.model_validate(found, from_attributes=True)


# --- timed mode's "Time's up" messages (super admins) ------------------------------------


def _rest_error(exc: Exception) -> HTTPException:
    if isinstance(exc, experiments.RestMessageNotFoundError):
        return HTTPException(status.HTTP_404_NOT_FOUND, "That message isn't there any more.")
    return HTTPException(status.HTTP_400_BAD_REQUEST, str(exc))


@router.get("/rest-messages", response_model=list[RestMessageOut])
def list_rest_messages(db: DbDep, _: SuperAdminDep) -> list[RestMessageOut]:
    return [RestMessageOut.model_validate(m) for m in experiments.rest_messages(db)]


@router.post("/rest-messages", response_model=RestMessageOut, status_code=201)
def add_rest_message(body: RestMessageIn, db: DbDep, _: SuperAdminDep) -> RestMessageOut:
    try:
        message = experiments.add_rest_message(db, body.title, body.body)
    except experiments.ExperimentError as exc:
        raise _rest_error(exc) from None
    return RestMessageOut.model_validate(message)


@router.patch("/rest-messages/{message_id}", response_model=RestMessageOut)
def update_rest_message(
    message_id: int, body: RestMessagePatch, db: DbDep, _: SuperAdminDep
) -> RestMessageOut:
    try:
        message = experiments.update_rest_message(db, message_id, body.title, body.body)
    except (experiments.ExperimentError, experiments.RestMessageNotFoundError) as exc:
        raise _rest_error(exc) from None
    return RestMessageOut.model_validate(message)


@router.delete("/rest-messages/{message_id}", status_code=204)
def delete_rest_message(message_id: int, db: DbDep, _: SuperAdminDep) -> Response:
    try:
        experiments.delete_rest_message(db, message_id)
    except experiments.RestMessageNotFoundError as exc:
        raise _rest_error(exc) from None
    return Response(status_code=204)


@router.get("/schedule")
def get_schedule(db: DbDep, actor: AdminDep, importer: ImporterDep) -> Any:
    """Today's planned checks (Australia/Sydney) and sources cooling down after a rate
    limit. Limited admins see only their sources' checks."""
    planned = importer_call(importer.schedule)
    allowed = scope.rule(db, actor)
    if allowed is None:
        return planned
    return scope.filter_schedule(db, allowed, planned, importer_call(importer.list_watches))


@router.delete("/cooldowns/{source_key}", status_code=status.HTTP_204_NO_CONTENT)
def reset_cooldown(source_key: str, db: DbDep, actor: AdminDep, importer: ImporterDep) -> Response:
    """Reset a source's rate limiter so its watches can be checked again now."""
    if not scope.key_allowed(db, scope.rule(db, actor), source_key):
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"{source_key} isn't cooling down.")
    importer_call(lambda: importer.reset_cooldown(source_key))
    return Response(status_code=status.HTTP_204_NO_CONTENT)


MAX_PLUGIN_BYTES = 20 * 1024 * 1024


@router.get("/plugins")
def list_plugins(importer: ImporterDep, _: SuperAdminDep) -> Any:
    """yt-dlp plugins: the folder, what loaded, load errors and the PyPI install."""
    return importer_call(importer.list_plugins)


@router.post("/plugins", status_code=status.HTTP_201_CREATED)
async def upload_plugin(
    request: Request,
    importer: ImporterDep,
    _: SuperAdminDep,
    name: str = Query(min_length=1, max_length=255),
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
def delete_plugin(name: str, importer: ImporterDep, _: SuperAdminDep) -> Response:
    importer_call(lambda: importer.delete_plugin(name))
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/plugins/reload", status_code=status.HTTP_202_ACCEPTED)
def reload_plugins(importer: ImporterDep, _: SuperAdminDep) -> Any:
    """Restart the importer to load plugins (once it isn't busy)."""
    return importer_call(importer.reload_plugins)


@router.patch("/users/{user_id}", response_model=UserOut)
def update_user(
    user_id: int, body: UserUpdateIn, db: DbDep, actor: AdminDep, settings: SettingsDep
) -> UserOut:
    user = users.get_user(db, user_id)
    if user is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "User not found.")
    if not scope.can_manage(db, actor, user):
        raise _forbidden("Only a super admin can change this account.")
    try:
        scope.check_role(actor, body.role)
    except scope.ScopeError as exc:
        raise _forbidden(exc) from None
    try:
        users.update_user(
            db,
            user,
            settings=settings,
            role=body.role,
            is_active=body.is_active,
            password=body.password,
            experimental=body.experimental,
        )
    except users.UserError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from None
    # Experimental features off: an obsession ends for good, so turning them back on
    # doesn't bring it back.
    if body.experimental is False:
        experiments.end_obsession(db, user.id)
    return _user_out(db, actor, user)


@router.delete("/users/{user_id}/obsession", response_model=UserOut)
def end_user_obsession(user_id: int, db: DbDep, actor: AdminDep) -> UserOut:
    """End a user's obsession mode now. Their feed goes back to normal."""
    user = users.get_user(db, user_id)
    if user is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "User not found.")
    if not scope.can_manage(db, actor, user):
        raise _forbidden("Only a super admin can change this account.")
    experiments.end_obsession(db, user.id)
    return _user_out(db, actor, user)


def _editable(db: DbDep, actor: User, subject: str, user: User | None) -> bool:
    if user is not None:
        return scope.can_manage(db, actor, user)
    return scope.can_edit_subject(db, actor, subject)


@router.get("/visibility", response_model=list[VisibilityOut])
def list_visibility(db: DbDep, actor: AdminDep) -> list[VisibilityOut]:
    """Guests first, then the new-user default (subject 'new_users'), then every user,
    with the sources each can see and whether they get videos. Limited admins see only
    their own sources, and can't change settings that reach past them."""
    allowed = scope.rule(db, actor)

    def out(subject: str, user: User | None, rule: visibility.Rule) -> VisibilityOut:
        return VisibilityOut.build(
            subject,
            user.id if user else None,
            user.username if user else None,
            scope.shown_rule(allowed, rule),
            _editable(db, actor, subject, user),
        )

    rows = [
        out(visibility.subject_for(user), user, rule)
        for user, rule in visibility.all_rules(db, users.list_users(db))
    ]
    new_users = out(SUBJECT_NEW_USERS, None, visibility.new_user_rule(db))
    return [rows[0], new_users, *rows[1:]]


def _save(
    db: DbDep, actor: User, subject: str, user: User | None, body: VisibilityIn
) -> VisibilityOut:
    if not _editable(db, actor, subject, user):
        raise _forbidden("Only a super admin can change this.")
    try:
        mode, ids, videos = scope.fit_rule(
            db, actor, body.mode, body.source_ids, body.videos, visibility.stored_rule(db, subject)
        )
        rule = visibility.set_subject_rule(
            db, subject, user.id if user else None, mode, ids, videos
        )
    except visibility.VisibilityError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from None
    return VisibilityOut.build(
        subject,
        user.id if user else None,
        user.username if user else None,
        scope.shown_rule(scope.rule(db, actor), rule),
    )


@router.put("/visibility/new-users", response_model=VisibilityOut)
def set_new_user_visibility(body: VisibilityIn, db: DbDep, actor: AdminDep) -> VisibilityOut:
    """What accounts created from now on start with. Existing users keep theirs."""
    return _save(db, actor, SUBJECT_NEW_USERS, None, body)


@router.put("/visibility/guest", response_model=VisibilityOut)
def set_guest_visibility(body: VisibilityIn, db: DbDep, actor: AdminDep) -> VisibilityOut:
    return _save(db, actor, SUBJECT_GUEST, None, body)


@router.put("/visibility/users/{user_id}", response_model=VisibilityOut)
def set_user_visibility(
    user_id: int, body: VisibilityIn, db: DbDep, actor: AdminDep
) -> VisibilityOut:
    user = users.get_user(db, user_id)
    if user is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "User not found.")
    return _save(db, actor, visibility.subject_for(user), user, body)
