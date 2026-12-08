"""User accounts: creating, updating, passwords and the first admin."""

from __future__ import annotations

import logging
import os
import re
import secrets
from pathlib import Path

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.config import Settings
from app.models import ROLE_SUPER_ADMIN, ROLES, User, UserSession
from app.services import collections, moods, visibility

log = logging.getLogger(__name__)

_hasher = PasswordHasher()

USERNAME_RE = re.compile(r"[a-z0-9][a-z0-9_.-]{1,31}")
MAX_PASSWORD_LENGTH = 1024


class UserError(ValueError):
    """A request that breaks an account rule. The message is safe to show."""


class UserExistsError(UserError):
    pass


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password_hash: str, password: str) -> bool:
    try:
        return _hasher.verify(password_hash, password)
    except (VerificationError, InvalidHashError):
        return False


def password_needs_rehash(password_hash: str) -> bool:
    return _hasher.check_needs_rehash(password_hash)


def normalise_username(username: str) -> str:
    return username.strip().lower()


def validate_username(username: str) -> str:
    name = normalise_username(username)
    if not USERNAME_RE.fullmatch(name):
        raise UserError(
            "Usernames are 2 to 32 characters: letters, numbers, dot, dash or underscore."
        )
    return name


def validate_password(password: str, settings: Settings) -> None:
    if len(password) < settings.min_password_length:
        raise UserError(f"Passwords must be at least {settings.min_password_length} characters.")
    if len(password) > MAX_PASSWORD_LENGTH:
        raise UserError(f"Passwords can be at most {MAX_PASSWORD_LENGTH} characters.")


def validate_role(role: str) -> None:
    if role not in ROLES:
        raise UserError(f"Role must be one of: {', '.join(ROLES)}.")


def get_user(db: Session, user_id: int) -> User | None:
    return db.get(User, user_id)


def get_user_by_username(db: Session, username: str) -> User | None:
    return db.scalar(select(User).where(User.username == normalise_username(username)))


def list_users(db: Session) -> list[User]:
    return list(db.scalars(select(User).order_by(User.username)))


def count_users(db: Session) -> int:
    return db.scalar(select(func.count()).select_from(User)) or 0


def count_active_super_admins(db: Session) -> int:
    query = select(func.count()).where(User.role == ROLE_SUPER_ADMIN, User.is_active.is_(True))
    return db.scalar(query) or 0


def revoke_sessions(db: Session, user_id: int, keep_session_id: str | None = None) -> None:
    """Log a user out everywhere, optionally keeping one session (the current one)."""
    query = delete(UserSession).where(UserSession.user_id == user_id)
    if keep_session_id is not None:
        query = query.where(UserSession.id != keep_session_id)
    db.execute(query)


def create_user(
    db: Session, *, username: str, password: str, role: str, settings: Settings
) -> User:
    name = validate_username(username)
    validate_password(password, settings)
    validate_role(role)
    if get_user_by_username(db, name) is not None:
        raise UserExistsError("That username is already taken.")
    user = User(username=name, password_hash=hash_password(password), role=role, is_active=True)
    db.add(user)
    db.flush()
    collections.ensure_builtin(db, user.id)
    moods.ensure_following(db, user.id)
    visibility.apply_new_user_rule(db, user)
    db.commit()
    log.info("Created %s account %r", role, name)
    return user


def update_user(
    db: Session,
    user: User,
    *,
    settings: Settings,
    role: str | None = None,
    is_active: bool | None = None,
    password: str | None = None,
    experimental: bool | None = None,
) -> User:
    """Admin edits: role, enabled, password reset, experimental features.

    Keeps at least one active super admin."""
    if role is not None:
        validate_role(role)
    if password is not None:
        validate_password(password, settings)

    loses_super = (
        user.is_super_admin
        and user.is_active
        and ((role is not None and role != ROLE_SUPER_ADMIN) or is_active is False)
    )
    if loses_super and count_active_super_admins(db) <= 1:
        raise UserError("There must always be at least one active super admin.")

    if role is not None:
        user.role = role
    if is_active is not None:
        user.is_active = is_active
    if experimental is not None:
        user.experimental = experimental
    if password is not None:
        user.password_hash = hash_password(password)
    if is_active is False or password is not None:
        revoke_sessions(db, user.id)
    db.commit()
    return user


def change_own_password(
    db: Session,
    user: User,
    *,
    current_password: str,
    new_password: str,
    settings: Settings,
    keep_session_id: str | None,
) -> None:
    if not verify_password(user.password_hash, current_password):
        raise UserError("Your current password is wrong.")
    validate_password(new_password, settings)
    user.password_hash = hash_password(new_password)
    revoke_sessions(db, user.id, keep_session_id=keep_session_id)
    db.commit()


INITIAL_PASSWORD_FILE = "initial-admin-password.txt"


def _write_initial_password(settings: Settings, username: str, password: str) -> Path:
    path = settings.data_dir / INITIAL_PASSWORD_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write(
            f"Tastebud first admin\nusername: {username}\npassword: {password}\n\n"
            "Log in, change this password in Settings, then delete this file.\n"
        )
    return path


def ensure_initial_admin(db: Session, settings: Settings) -> User | None:
    """Create the first admin if there are no users.

    Uses ADMIN_USERNAME / ADMIN_PASSWORD. Without ADMIN_PASSWORD a random password
    is generated and written to <data>/initial-admin-password.txt (never logged).
    """
    if count_users(db) > 0:
        return None
    if not settings.admin_username:
        log.warning("No users exist and ADMIN_USERNAME is empty, so no admin was created.")
        return None
    generated = not settings.admin_password
    password = secrets.token_urlsafe(15) if generated else settings.admin_password
    try:
        user = create_user(
            db,
            username=settings.admin_username,
            password=password,
            role=ROLE_SUPER_ADMIN,
            settings=settings,
        )
    except UserError as exc:
        db.rollback()
        log.error("Could not create the first admin from ADMIN_USERNAME / ADMIN_PASSWORD: %s", exc)
        return None
    if generated:
        path = _write_initial_password(settings, user.username, password)
        log.warning("First admin %r created. Its password is in %s", user.username, path)
    return user
