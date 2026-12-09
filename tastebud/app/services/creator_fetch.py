"""Opening a creator's videos asks the importer for more of them (CLAUDE.md section 6).

A one-off import of the creator's URL on their source, REQUEST_IMPORT_LIMIT deep at
first and twice as deep each time it's opened again within a day (up to MAX_DEPTH), so
going back to a creator digs further into their history. At most one per creator every
FETCH_GAP, and never while one is still running. The app polls for the videos it brings.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy.orm import Session

from app.db import utcnow
from app.models import Creator, CreatorFetch, Source, User
from app.services import sources
from app.services.importer_client import ImporterClient, ImporterError

log = logging.getLogger(__name__)

FETCH_GAP = timedelta(minutes=10)
RESET_AFTER = timedelta(days=1)  # after this, start shallow again: new videos are on top
MAX_DEPTH = 1000
ACTIVE = ("queued", "running")


@dataclass(frozen=True)
class FetchState:
    # queued / running / done / failed (the importer job), "recent" (one ran a moment
    # ago, so none now), "none" (no fetch: no creator URL for the source, or the importer
    # couldn't be reached).
    status: str
    job_id: int | None


def _job_status(importer: ImporterClient, job_id: int) -> str:
    try:
        return str(importer.get_job(job_id).get("status") or "unknown")
    except ImporterError:
        return "unknown"


def start(
    db: Session,
    user: User,
    creator: Creator,
    importer: ImporterClient,
    first_limit: int,
    now: datetime | None = None,
) -> FetchState:
    """Ask the importer for more of the creator, unless it's too soon or one is running."""
    now = now or utcnow()
    row = db.get(CreatorFetch, creator.id)
    if row is not None and row.job_id is not None:
        status = _job_status(importer, row.job_id)
        if status in ACTIVE:
            return FetchState(status, row.job_id)
    if row is not None and row.fetched_at is not None and now - row.fetched_at < FETCH_GAP:
        return FetchState("recent", row.job_id)
    source = db.get(Source, creator.source_id)
    if source is None or not source.is_enabled or source.kind != "video":
        return FetchState("none", None)
    depth = first_limit
    if row is not None and row.depth and row.fetched_at and now - row.fetched_at < RESET_AFTER:
        depth = min(MAX_DEPTH, max(first_limit, row.depth * 2))
    try:
        url = sources.build_watch_url(source, "creator", creator.handle or creator.name)
        job = importer.start_import(url, depth, origin="fetch", requested_by=user.username)
    except (ImporterError, sources.SourceError) as exc:
        log.warning("Fetch for creator %s: %s", creator.id, exc)
        return FetchState("none", None)
    if row is None:
        row = CreatorFetch(creator_id=creator.id)
        db.add(row)
    row.job_id = job.get("id")
    row.depth = depth
    row.fetched_at = now
    db.commit()
    return FetchState(str(job.get("status") or "queued"), row.job_id)


def status(db: Session, creator_id: int, importer: ImporterClient) -> FetchState:
    """How the creator's latest fetch is going."""
    row = db.get(CreatorFetch, creator_id)
    if row is None or row.job_id is None:
        return FetchState("none", None)
    return FetchState(_job_status(importer, row.job_id), row.job_id)
