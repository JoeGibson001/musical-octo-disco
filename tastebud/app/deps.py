"""FastAPI dependencies: settings, DB session, current viewer, role checks, CSRF, tokens."""

from __future__ import annotations

import hmac
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Annotated

from fastapi import Depends, HTTPException, Request, status
from sqlalchemy.orm import Session

from app.config import Settings
from app.models import User, UserSession
from app.services.auth import CSRF_HEADER, SESSION_COOKIE, load_session

UNSAFE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})


def get_settings(request: Request) -> Settings:
    return request.app.state.settings


def get_db(request: Request) -> Iterator[Session]:
    with request.app.state.sessionmaker() as db:
        yield db


SettingsDep = Annotated[Settings, Depends(get_settings)]
DbDep = Annotated[Session, Depends(get_db)]


@dataclass
class Viewer:
    """Whoever is making the request. A guest has no user and no session."""

    user: User | None = None
    session: UserSession | None = None

    @property
    def is_guest(self) -> bool:
        return self.user is None


def get_viewer(request: Request, db: DbDep, settings: SettingsDep) -> Viewer:
    session = load_session(db, request.cookies.get(SESSION_COOKIE), settings)
    if session is None:
        return Viewer()
    return Viewer(user=session.user, session=session)


ViewerDep = Annotated[Viewer, Depends(get_viewer)]


def require_user(viewer: ViewerDep) -> User:
    if viewer.user is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Please log in.")
    return viewer.user


UserDep = Annotated[User, Depends(require_user)]


def require_admin(user: UserDep) -> User:
    if not user.is_admin:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Admins only.")
    return user


AdminDep = Annotated[User, Depends(require_admin)]


def csrf_protect(request: Request, viewer: ViewerDep) -> None:
    """Writes made with a session cookie must echo the session's CSRF token in a header."""
    if request.method not in UNSAFE_METHODS or viewer.session is None:
        return
    sent = request.headers.get(CSRF_HEADER, "")
    if not sent or not hmac.compare_digest(sent.encode(), viewer.session.csrf_token.encode()):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Missing or invalid CSRF token.")


def bearer_token_matches(request: Request, expected: str) -> bool:
    scheme, _, token = request.headers.get("Authorization", "").partition(" ")
    if not expected or scheme.lower() != "bearer" or not token:
        return False
    return hmac.compare_digest(token.strip().encode(), expected.encode())


PROXY_HEADERS = ("x-forwarded-for", "x-forwarded-host", "x-real-ip", "forwarded")


def require_importer_token(request: Request, settings: SettingsDep) -> None:
    # The importer calls us directly on the compose network. Anything that came
    # through a reverse proxy (SWAG) is from outside, so /internal doesn't exist.
    if any(h in request.headers for h in PROXY_HEADERS):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not Found")
    if not bearer_token_matches(request, settings.importer_token):
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED,
            "Invalid or missing token.",
            headers={"WWW-Authenticate": "Bearer"},
        )


def client_ip(request: Request) -> str:
    # Uvicorn's --proxy-headers fills this from X-Forwarded-For when the
    # request comes from a trusted proxy (FORWARDED_ALLOW_IPS).
    return request.client.host if request.client else "unknown"
