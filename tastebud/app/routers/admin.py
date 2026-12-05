"""Admin API: /api/v1/admin. Every route here requires the admin role."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status

from app.deps import DbDep, SettingsDep, csrf_protect, require_admin
from app.schemas.users import UserCreateIn, UserOut, UserUpdateIn
from app.services import users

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
