"""Serves the front end: the HTML shell, the PWA manifest and the service worker."""

from __future__ import annotations

from functools import cache
from pathlib import Path

from fastapi import APIRouter
from fastapi.responses import FileResponse, RedirectResponse, Response

from app.deps import SettingsDep, ViewerDep

STATIC_DIR = Path(__file__).resolve().parents[2] / "static"

router = APIRouter(include_in_schema=False)

NO_CACHE = {"Cache-Control": "no-cache"}


@router.get("/")
def index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html", headers=NO_CACHE)


@router.get("/admin", response_model=None)
def admin_page(viewer: ViewerDep) -> FileResponse | RedirectResponse:
    """The advanced admin page (videos, tags, creators, users). Everyone else goes home;
    the admin API checks the role itself too."""
    if viewer.user is None or not viewer.user.is_admin:
        return RedirectResponse("/", status_code=303)
    return FileResponse(STATIC_DIR / "admin.html", headers=NO_CACHE)


@router.get("/favicon.ico")
def favicon() -> FileResponse:
    return FileResponse(STATIC_DIR / "icons" / "favicon.ico")


@router.get("/manifest.webmanifest")
def manifest() -> FileResponse:
    return FileResponse(
        STATIC_DIR / "manifest.webmanifest",
        media_type="application/manifest+json",
        headers=NO_CACHE,
    )


@cache
def _service_worker_source() -> str:
    return (STATIC_DIR / "sw.js").read_text(encoding="utf-8")


@router.get("/sw.js")
def service_worker(settings: SettingsDep) -> Response:
    """Served from the root so it controls the whole app. The version in the
    cache name changes on every release, so the app shell is refreshed."""
    body = _service_worker_source().replace("__VERSION__", settings.version)
    return Response(
        body,
        media_type="text/javascript",
        headers={**NO_CACHE, "Service-Worker-Allowed": "/"},
    )
