"""Admin API: /api/v1/admin. Every route here requires the admin role."""

from __future__ import annotations

from collections.abc import Callable
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request, status

from app.deps import DbDep, SettingsDep, csrf_protect, require_admin
from app.schemas.feed import VisibilityIn, VisibilityOut
from app.schemas.media import ImportIn, SourceOut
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
        code = exc.status_code if exc.status_code in (400, 404, 409, 422) else 502
        raise HTTPException(code, f"Importer: {exc.detail}") from None


@router.get("/sources", response_model=list[SourceOut])
def list_sources(db: DbDep) -> list[SourceOut]:
    return [SourceOut.model_validate(s) for s in sources.list_sources(db)]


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
