"""Requests API: /api/v1/requests. Requesters and admins: import videos, fetch more of a
creator or tag, and manage watches. Admin-only importer tools stay under /api/v1/admin.

Everyone but super admins works only with the sources they can see (services/scope.py):
watches and jobs on other sites are left out of the lists and act as if they don't exist,
and URLs must be on a site they can see.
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
from app.schemas.media import (
    FetchIn,
    FollowedOut,
    FollowResultOut,
    ImportIn,
    SourceOut,
    WatchIn,
    WatchPatch,
)
from app.services import follows, scope, sources, taste, visibility

# require_requester runs first so guests get 401 and users 403 before any CSRF check.
router = APIRouter(
    prefix="/api/v1/requests",
    tags=["requests"],
    dependencies=[Depends(require_requester), Depends(csrf_protect)],
)


def _usable_source(db: DbDep, user: User, source_id: int | None) -> Source:
    """An enabled source the user can see (super admins: any enabled source)."""
    source = db.get(Source, source_id) if source_id is not None else None
    if source is None or not source.is_enabled:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Choose a source.")
    if not user.is_super_admin and not visibility.rule_for(db, user).allows(source.id):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Choose a source.")
    return source


@router.get("/sources", response_model=list[SourceOut])
def list_sources(db: DbDep, user: RequesterDep) -> list[SourceOut]:
    """Enabled sources this user can import from, with their creator and tag URL suffixes."""
    rule = scope.rule(db, user)
    return [
        SourceOut.model_validate(s)
        for s in sources.list_sources(db)
        if s.is_enabled and s.kind in IMPORT_KINDS and (rule is None or rule.allows(s.id))
    ]


# Movies and TV and Date ideas sources aren't sites to import links from.
IMPORT_KINDS = ("video", "recipe")


def _site_for(db: DbDep, user: User, url: str) -> Source | None:
    """The source a URL is on. Everyone but super admins needs it to be one they can see."""
    matched = sources.source_for_url(db, url)
    blocked = matched is not None and matched.kind not in IMPORT_KINDS
    if blocked or not scope.allows(scope.rule(db, user), matched.id if matched else None):
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST, "That URL isn't on a site you can import from."
        )
    return matched


def _recipe_site(db: DbDep, user: User, url: str) -> Source | None:
    """The recipe source a URL is on, if it is on one (its pages are imported as recipes)."""
    matched = _site_for(db, user, url)
    return matched if matched is not None and matched.kind == "recipe" else None


@router.post("/import", status_code=status.HTTP_202_ACCEPTED)
def start_import(body: ImportIn, db: DbDep, user: RequesterDep, importer: ImporterDep) -> Any:
    """One-off download of a video, channel or playlist URL, or of recipes from a recipe
    website (a recipe page, a listing page or a sitemap)."""
    site = _recipe_site(db, user, body.url)
    platform = site.platform if site else None
    return importer_call(
        lambda: importer.start_import(
            body.url, body.limit, platform, origin="import", requested_by=user.username
        )
    )


@router.post("/fetch", status_code=status.HTTP_202_ACCEPTED)
def fetch_more(
    body: FetchIn, db: DbDep, user: RequesterDep, settings: SettingsDep, importer: ImporterDep
) -> Any:
    """Import the most recent videos of a creator, or of a tag on a source, right now.

    The URL is built from the source's creator or tag suffix, like a watch. Videos
    already in the library are skipped.
    """
    # Only creators and tags the user can see (the answer names them in its URL).
    rule = None if user.is_super_admin else visibility.rule_for(db, user)
    if body.kind == "creator":
        creator = db.get(Creator, body.id)
        if creator is None or (rule is not None and creator.is_hidden):
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Creator not found.")
        source = _usable_source(db, user, creator.source_id)
        name = creator.handle or creator.name
    else:
        tag = db.get(Tag, body.id)
        if tag is None or (rule is not None and not taste.is_visible(db, rule, "tag", tag.id)):
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Tag not found.")
        source = _usable_source(db, user, body.source_id)
        name = tag.name
    try:
        url = sources.build_watch_url(source, body.kind, name)
    except sources.SourceError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from None
    limit = settings.request_import_limit
    job = importer_call(
        lambda: importer.start_import(url, limit, origin="fetch", requested_by=user.username)
    )
    return {**job, "label": sources.watch_label(source, body.kind, name), "limit": limit}


@router.get("/jobs")
def list_jobs(db: DbDep, user: RequesterDep, importer: ImporterDep, limit: int = 50) -> Any:
    jobs = importer_call(lambda: importer.list_jobs(min(max(limit, 1), 500)))
    return scope.filter_jobs(db, scope.rule(db, user), jobs)


@router.get("/jobs/{job_id}")
def get_job(job_id: int, db: DbDep, user: RequesterDep, importer: ImporterDep) -> Any:
    job = importer_call(lambda: importer.get_job(job_id))
    if not scope.filter_jobs(db, scope.rule(db, user), [job]):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Job not found.")
    return job


@router.get("/watches")
def list_watches(db: DbDep, user: RequesterDep, importer: ImporterDep) -> Any:
    """Creator, tag and URL watches, with their next check and last result."""
    return scope.filter_watches(db, scope.rule(db, user), importer_call(importer.list_watches))


def _own_watch(db: DbDep, user: User, importer: ImporterDep, watch_id: int) -> None:
    """404 unless the watch is on a source this user can see (super admins: any)."""
    allowed = scope.rule(db, user)
    if allowed is None:
        return
    mine = scope.filter_watches(db, allowed, importer_call(importer.list_watches))
    if not any(w.get("id") == watch_id for w in mine):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Watch not found.")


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
        matched = _site_for(db, user, body.url)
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
def update_watch(
    watch_id: int, body: WatchPatch, db: DbDep, user: RequesterDep, importer: ImporterDep
) -> Any:
    """Turn a watch on or off, rename it, or change its URL.

    A new URL is matched to a source by its host, like a new URL watch, so rate
    limits and the proxy setting follow the site it now points at.
    """
    _own_watch(db, user, importer, watch_id)
    payload: dict[str, Any] = body.model_dump(exclude_none=True)
    if body.url is not None:
        payload["url"] = body.url.strip()
        matched = _site_for(db, user, payload["url"])
        payload["platform"] = matched.platform if matched else None
        payload["source_id"] = matched.id if matched else None
        payload["media"] = "recipe" if matched is not None and matched.kind == "recipe" else "video"
    return importer_call(lambda: importer.update_watch(watch_id, payload))


@router.delete("/watches/{watch_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_watch(watch_id: int, db: DbDep, user: RequesterDep, importer: ImporterDep) -> Response:
    _own_watch(db, user, importer, watch_id)
    importer_call(lambda: importer.delete_watch(watch_id))
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/watches/{watch_id}/check", status_code=status.HTTP_202_ACCEPTED)
def check_watch(watch_id: int, db: DbDep, user: RequesterDep, importer: ImporterDep) -> Any:
    """Check now (doesn't change the rest of today's schedule)."""
    _own_watch(db, user, importer, watch_id)
    return importer_call(lambda: importer.check_watch(watch_id))


# --- following creators -------------------------------------------------------------------


@router.get("/follows", response_model=list[FollowedOut])
def list_follows(db: DbDep, user: RequesterDep) -> list[FollowedOut]:
    """The creators you follow, latest first (ones you can no longer see are left out)."""
    followed = follows.list_followed(db, user.id)
    seen = {c.id for c, _ in followed}
    if not user.is_super_admin:
        seen = taste.visible_ids(db, visibility.rule_for(db, user), "creator", seen)
    return [
        FollowedOut(
            id=c.id,
            name=c.name,
            handle=c.handle,
            source_id=c.source_id,
            avatar_url=f"/media/avatars/{c.id}",
            followed_at=f.created_at,
        )
        for c, f in follows.list_followed(db, user.id)
        if c.id in seen
    ]


@router.put("/follows/{creator_id}", response_model=FollowResultOut)
def follow_creator(
    creator_id: int, db: DbDep, user: RequesterDep, settings: SettingsDep, importer: ImporterDep
) -> FollowResultOut:
    """Follow a creator: fetch their latest videos now, keep a watch on them, add them to
    your Following mood and lean your feed towards them."""
    creator = db.get(Creator, creator_id)
    source = db.get(Source, creator.source_id) if creator else None
    visible = source is not None and (
        user.is_super_admin
        or (
            not (creator is not None and creator.is_hidden)
            and visibility.rule_for(db, user).allows(source.id)
        )
    )
    if creator is None or source is None or not visible:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Creator not found.")
    follows.follow(db, user, creator)
    if not source.is_enabled:
        result = follows.WatchResult(note=f"{source.name} is turned off, so nothing is fetched.")
    else:
        result = follows.start_watching(
            importer, source, creator, user.username, settings.request_import_limit
        )
    return FollowResultOut(
        creator_id=creator.id,
        following=True,
        watch_id=result.watch_id,
        job_id=result.job_id,
        note=result.note,
    )


@router.delete("/follows/{creator_id}", response_model=FollowResultOut)
def unfollow_creator(
    creator_id: int, db: DbDep, user: RequesterDep, importer: ImporterDep
) -> FollowResultOut:
    """Unfollow. Their follow watch goes when nobody follows them any more."""
    creator = db.get(Creator, creator_id)
    if creator is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Creator not found.")
    if not follows.unfollow(db, user, creator.id):
        return FollowResultOut(creator_id=creator.id, following=False)
    result = follows.stop_watching(db, importer, db.get(Source, creator.source_id), creator)
    return FollowResultOut(
        creator_id=creator.id,
        following=False,
        watch_id=result.watch_id,
        watch_removed=result.removed,
        note=result.note,
    )
