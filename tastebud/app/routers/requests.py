"""Requests API: /api/v1/requests. Requesters and admins: import videos, fetch more of a
creator or tag, and manage watches. Admin-only importer tools stay under /api/v1/admin.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Response, status

from app.deps import (
    DbDep,
    ImporterDep,
    RequesterDep,
    SettingsDep,
    csrf_protect,
    importer_call,
    require_requester,
)
from app.models import Creator, Source, Tag, User
from app.schemas.media import FetchIn, ImportIn, SourceOut, WatchIn, WatchPatch
from app.services import sources, visibility

# require_requester runs first so guests get 401 and users 403 before any CSRF check.
router = APIRouter(
    prefix="/api/v1/requests",
    tags=["requests"],
    dependencies=[Depends(require_requester), Depends(csrf_protect)],
)


def _usable_source(db: DbDep, user: User, source_id: int | None) -> Source:
    """An enabled source the user can see (admins: any enabled source)."""
    source = db.get(Source, source_id) if source_id is not None else None
    if source is None or not source.is_enabled:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Choose a source.")
    if not user.is_admin and not visibility.rule_for(db, user).allows(source.id):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Choose a source.")
    return source


@router.get("/sources", response_model=list[SourceOut])
def list_sources(db: DbDep, user: RequesterDep) -> list[SourceOut]:
    """Enabled sources this user can import from, with their creator and tag URL suffixes."""
    rule = None if user.is_admin else visibility.rule_for(db, user)
    return [
        SourceOut.model_validate(s)
        for s in sources.list_sources(db)
        if s.is_enabled and (rule is None or rule.allows(s.id))
    ]


def _recipe_site(db: DbDep, url: str) -> Source | None:
    """The recipe source a URL is on, if it is on one (its pages are imported as recipes)."""
    matched = sources.source_for_url(db, url)
    return matched if matched is not None and matched.kind == "recipe" else None


@router.post("/import", status_code=status.HTTP_202_ACCEPTED)
def start_import(body: ImportIn, db: DbDep, importer: ImporterDep) -> Any:
    """One-off download of a video, channel or playlist URL, or of recipes from a recipe
    website (a recipe page, a listing page or a sitemap)."""
    site = _recipe_site(db, body.url)
    platform = site.platform if site else None
    return importer_call(lambda: importer.start_import(body.url, body.limit, platform))


@router.post("/fetch", status_code=status.HTTP_202_ACCEPTED)
def fetch_more(
    body: FetchIn, db: DbDep, user: RequesterDep, settings: SettingsDep, importer: ImporterDep
) -> Any:
    """Import the most recent videos of a creator, or of a tag on a source, right now.

    The URL is built from the source's creator or tag suffix, like a watch. Videos
    already in the library are skipped.
    """
    if body.kind == "creator":
        creator = db.get(Creator, body.id)
        if creator is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Creator not found.")
        source = _usable_source(db, user, creator.source_id)
        name = creator.handle or creator.name
    else:
        tag = db.get(Tag, body.id)
        if tag is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Tag not found.")
        source = _usable_source(db, user, body.source_id)
        name = tag.name
    try:
        url = sources.build_watch_url(source, body.kind, name)
    except sources.SourceError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from None
    limit = settings.request_import_limit
    job = importer_call(lambda: importer.start_import(url, limit))
    return {**job, "label": sources.watch_label(source, body.kind, name), "limit": limit}


@router.get("/jobs")
def list_jobs(importer: ImporterDep, limit: int = 50) -> Any:
    return importer_call(lambda: importer.list_jobs(min(max(limit, 1), 500)))


@router.get("/jobs/{job_id}")
def get_job(job_id: int, importer: ImporterDep) -> Any:
    return importer_call(lambda: importer.get_job(job_id))


@router.get("/watches")
def list_watches(importer: ImporterDep) -> Any:
    """Creator, tag and URL watches, with their next check and last result."""
    return importer_call(importer.list_watches)


@router.post("/watches", status_code=status.HTTP_201_CREATED)
def create_watch(body: WatchIn, db: DbDep, user: RequesterDep, importer: ImporterDep) -> Any:
    """Watch a creator or tag on a source (URL built from its suffix), or any URL."""
    if body.kind in ("creator", "tag"):
        source = _usable_source(db, user, body.source_id)
        name = (body.name or "").strip().lstrip("@#").strip()
        try:
            url = sources.build_watch_url(source, body.kind, name)
        except sources.SourceError as exc:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from None
        payload: dict[str, Any] = {
            "kind": body.kind,
            "url": url,
            "name": name,
            "platform": source.platform,
            "source_id": source.id,
            "label": sources.watch_label(source, body.kind, name),
            "enabled": body.enabled,
        }
    else:
        if not body.url:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "Enter the URL to watch.")
        matched = sources.source_for_url(db, body.url)
        payload = {
            "kind": "url",
            "url": body.url.strip(),
            "platform": matched.platform if matched else None,
            "source_id": matched.id if matched else None,
            "enabled": body.enabled,
        }
        if matched is not None and matched.kind == "recipe":
            payload["media"] = "recipe"
    return importer_call(lambda: importer.create_watch(payload))


@router.patch("/watches/{watch_id}")
def update_watch(watch_id: int, body: WatchPatch, db: DbDep, importer: ImporterDep) -> Any:
    """Turn a watch on or off, rename it, or change its URL.

    A new URL is matched to a source by its host, like a new URL watch, so rate
    limits and the proxy setting follow the site it now points at.
    """
    payload: dict[str, Any] = body.model_dump(exclude_none=True)
    if body.url is not None:
        payload["url"] = body.url.strip()
        matched = sources.source_for_url(db, payload["url"])
        payload["platform"] = matched.platform if matched else None
        payload["source_id"] = matched.id if matched else None
        payload["media"] = "recipe" if matched is not None and matched.kind == "recipe" else "video"
    return importer_call(lambda: importer.update_watch(watch_id, payload))


@router.delete("/watches/{watch_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_watch(watch_id: int, importer: ImporterDep) -> Response:
    importer_call(lambda: importer.delete_watch(watch_id))
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/watches/{watch_id}/check", status_code=status.HTTP_202_ACCEPTED)
def check_watch(watch_id: int, importer: ImporterDep) -> Any:
    """Check now (doesn't change the rest of today's schedule)."""
    return importer_call(lambda: importer.check_watch(watch_id))
