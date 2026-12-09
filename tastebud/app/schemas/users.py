"""Schemas for logins and user accounts."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

Role = Literal["superadmin", "admin", "requester", "user"]


class UserObsessionOut(BaseModel):
    """The creator a user is obsessed with right now (experimental obsession mode)."""

    creator_id: int
    name: str
    until: datetime


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    username: str
    role: Role
    is_active: bool
    created_at: datetime
    last_login_at: datetime | None
    # An admin turned on experimental features for this account.
    experimental: bool = False
    # False: a limited admin can't change this account (super admins, themselves, or
    # accounts that see sources they don't).
    can_manage: bool = True
    # Only in the admin list: obsession mode, while it's on (an admin can end it).
    obsession: UserObsessionOut | None = None


class MeOut(BaseModel):
    user: UserOut | None
    version: str
    # Play time after which a video counts as watched (the player reports it).
    watched_seconds: float = 3.0
    # False: recipes only (no video feed); the app opens on Recipes.
    videos: bool = True


class LoginIn(BaseModel):
    username: str = Field(max_length=64)
    password: str = Field(max_length=1024)


class PasswordChangeIn(BaseModel):
    current_password: str = Field(max_length=1024)
    new_password: str = Field(max_length=1024)


class UserCreateIn(BaseModel):
    username: str = Field(max_length=64)
    password: str = Field(max_length=1024)
    role: Role = "user"


class UserUpdateIn(BaseModel):
    role: Role | None = None
    is_active: bool | None = None
    password: str | None = Field(default=None, max_length=1024)
    experimental: bool | None = None
