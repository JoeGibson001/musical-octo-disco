"""FastAPI dependencies: settings, DB session, current viewer, role checks, CSRF, tokens."""

from __future__ import annotations

import hmac
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from typing import Annotated, Any

from fastapi import Depends, HTTPException, Request, status
from sqlalchemy.orm import Session

from app.config import Settings
from app.models import User, UserSession
from app.services import experiments
from app.services.auth import CSRF_HEADER, SESSION_COOKIE, load_session
from app.services.importer_client import ImporterClient, ImporterError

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


def require_super_admin(user: UserDep) -> User:
    if not user.is_super_admin:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Super admins only.")
    return user


SuperAdminDep = Annotated[User, Depends(require_super_admin)]


def require_requester(user: UserDep) -> User:
    if not user.can_request:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Requesters and admins only.")
    return user


RequesterDep = Annotated[User, Depends(require_requester)]


def content_gate(viewer: ViewerDep, db: DbDep) -> None:
    """Experimental timed mode: no content (feeds, videos, recipes, pictures) without a
    running timer, or during the cooldown after one. 423 with the state and when it ends."""
    blocked = experiments.block(db, viewer.user)
    if blocked is not None:
        raise HTTPException(
            status.HTTP_423_LOCKED,
            {
                "code": "timed",
                "state": blocked.state,
                "until": blocked.until.isoformat() if blocked.until else None,
            },
        )


ContentGate = Depends(content_gate)


def obsession_guard(db: Session, user: User | None, creator_id: int | None) -> None:
    """Experimental obsession mode: anything not by the obsession creator is 423 (with
    who it is and until when) until midnight. creator_id None: not a video at all."""
    obsession = experiments.obsession_for(db, user)
    if obsession is None or obsession.creator.id == creator_id:
        return
    creator = obsession.creator
    raise HTTPException(
        status.HTTP_423_LOCKED,
        {
            "code": "obsession",
            "creator_id": creator.id,
            "name": f"@{creator.handle}" if creator.handle else creator.name,
            "until": obsession.until.isoformat(),
        },
    )


def not_obsessed(viewer: ViewerDep, db: DbDep) -> None:
    obsession_guard(db, viewer.user, None)


NotObsessed = Depends(not_obsessed)


def allowance_page(db: Session, user: User | None, kind: str, have: set[int], page: int) -> int:
    """Experimental daily allowance: the size of the next main feed page, or 423 when
    today's allowance is used up (counting what the app already has)."""
    try:
        return experiments.allowance_page(db, user, kind, have, page)
    except experiments.AllowanceUsedUp as exc:
        raise HTTPException(
            status.HTTP_423_LOCKED,
            {
                "code": "allowance",
                "daily": exc.today.daily,
                "used": exc.today.used,
                "resets_at": exc.today.resets_at.isoformat(),
            },
        ) from None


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


def get_importer(request: Request) -> ImporterClient:
    return request.app.state.importer


ImporterDep = Annotated[ImporterClient, Depends(get_importer)]


def importer_call(fn: Callable[[], Any]) -> Any:
    """Run an importer API call; its errors become HTTP errors with a readable message."""
    try:
        return fn()
    except ImporterError as exc:
        code = exc.status_code if exc.status_code in (400, 404, 409, 413, 422) else 502
        raise HTTPException(code, f"Importer: {exc.detail}") from None
