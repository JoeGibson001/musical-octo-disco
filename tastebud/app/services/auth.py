"""Logins, sessions, cookies and login rate limiting."""

from __future__ import annotations

import hashlib
import math
import secrets
from datetime import datetime, timedelta
from functools import cache

from fastapi import Response
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.config import Settings
from app.db import utcnow
from app.models import LoginFailure, User, UserSession
from app.services.users import (
    get_user_by_username,
    hash_password,
    normalise_username,
    password_needs_rehash,
    verify_password,
)

SESSION_COOKIE = "tastebud_session"
CSRF_COOKIE = "tastebud_csrf"
CSRF_HEADER = "X-CSRF-Token"

# Sessions slide: a visit after this long pushes the expiry out again.
SESSION_TOUCH_INTERVAL = timedelta(hours=1)


class InvalidCredentialsError(Exception):
    pass


class RateLimitedError(Exception):
    def __init__(self, retry_after: int) -> None:
        super().__init__("Too many failed logins.")
        self.retry_after = retry_after


@cache
def _dummy_hash() -> str:
    # Checked when the username doesn't exist, so timing doesn't reveal valid usernames.
    return hash_password(secrets.token_urlsafe(16))


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _failures_since(
    db: Session, since: datetime, *conditions: object
) -> tuple[int, datetime | None]:
    query = select(func.count(), func.min(LoginFailure.created_at)).where(
        LoginFailure.created_at >= since, *conditions
    )
    count, oldest = db.execute(query).one()
    if oldest is not None and oldest.tzinfo is None:
        # func.min bypasses the UTCDateTime type, so mark it as UTC here.
        oldest = oldest.replace(tzinfo=utcnow().tzinfo)
    return count, oldest


def check_login_rate(db: Session, *, username: str, ip: str, settings: Settings) -> None:
    """Raise RateLimitedError after too many recent failures for this account or this IP."""
    window = timedelta(minutes=settings.login_window_minutes)
    now = utcnow()
    for condition in (LoginFailure.username == username, LoginFailure.ip == ip):
        count, oldest = _failures_since(db, now - window, condition)
        if count >= settings.login_max_failures:
            wait = (oldest + window - now).total_seconds() if oldest else window.total_seconds()
            raise RateLimitedError(retry_after=max(1, math.ceil(wait)))


def authenticate(db: Session, *, username: str, password: str, ip: str, settings: Settings) -> User:
    name = normalise_username(username)[:64]
    check_login_rate(db, username=name, ip=ip, settings=settings)

    user = get_user_by_username(db, name)
    if user is None:
        verify_password(_dummy_hash(), password)
        ok = False
    else:
        ok = verify_password(user.password_hash, password) and user.is_active

    if not ok or user is None:
        db.add(LoginFailure(username=name, ip=ip[:64], created_at=utcnow()))
        db.commit()
        raise InvalidCredentialsError

    if password_needs_rehash(user.password_hash):
        user.password_hash = hash_password(password)
    user.last_login_at = utcnow()
    db.execute(delete(LoginFailure).where(LoginFailure.username == name))
    db.commit()
    return user


def create_session(
    db: Session, user: User, *, settings: Settings, ip: str | None, user_agent: str | None
) -> tuple[str, UserSession]:
    """Start a login. Returns the raw cookie token (never stored) and the session row."""
    token = secrets.token_urlsafe(32)
    now = utcnow()
    session = UserSession(
        id=hash_token(token),
        user_id=user.id,
        csrf_token=secrets.token_urlsafe(32),
        created_at=now,
        last_seen_at=now,
        expires_at=now + timedelta(days=settings.session_days),
        ip=(ip or "")[:64] or None,
        user_agent=(user_agent or "")[:255] or None,
    )
    db.add(session)
    db.commit()
    return token, session


def load_session(db: Session, token: str | None, settings: Settings) -> UserSession | None:
    if not token:
        return None
    session = db.get(UserSession, hash_token(token))
    if session is None:
        return None
    now = utcnow()
    if session.expires_at <= now or not session.user.is_active:
        db.delete(session)
        db.commit()
        return None
    if now - session.last_seen_at >= SESSION_TOUCH_INTERVAL:
        session.last_seen_at = now
        session.expires_at = now + timedelta(days=settings.session_days)
        db.commit()
    return session


def end_session(db: Session, session: UserSession) -> None:
    db.delete(session)
    db.commit()


def prune(db: Session, settings: Settings) -> None:
    """Remove expired sessions and login failures older than the rate-limit window."""
    now = utcnow()
    db.execute(delete(UserSession).where(UserSession.expires_at <= now))
    cutoff = now - timedelta(minutes=settings.login_window_minutes)
    db.execute(delete(LoginFailure).where(LoginFailure.created_at < cutoff))
    db.commit()


def set_session_cookies(
    response: Response, token: str, csrf_token: str, settings: Settings
) -> None:
    max_age = settings.session_days * 86400
    response.set_cookie(
        SESSION_COOKIE,
        token,
        max_age=max_age,
        httponly=True,
        secure=settings.cookie_secure,
        samesite="lax",
        path="/",
    )
    # Readable by our JS so it can echo it back in the X-CSRF-Token header.
    response.set_cookie(
        CSRF_COOKIE,
        csrf_token,
        max_age=max_age,
        httponly=False,
        secure=settings.cookie_secure,
        samesite="lax",
        path="/",
    )


def clear_session_cookies(response: Response, settings: Settings) -> None:
    for name, httponly in ((SESSION_COOKIE, True), (CSRF_COOKIE, False)):
        response.delete_cookie(
            name, path="/", secure=settings.cookie_secure, httponly=httponly, samesite="lax"
        )
