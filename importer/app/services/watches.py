"""Watches (creators, tags and URLs to check for new videos) and rate-limit cooldowns.

The URL of a creator or tag watch is built by tastebud from its source's URL
suffixes (sources live in tastebud's database), so the importer just stores it.

Cooldowns are per source: the watch's platform (e.g. "youtube"), or the URL's
host when a URL watch has no platform. When a source answers with HTTP 429 (or a
similar "slow down"), its watches are skipped for RATE_LIMIT_COOLDOWN_HOURS,
doubling on each repeat. A successful check of that source resets it.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from urllib.parse import urlsplit

from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import Settings
from app.db import utcnow
from app.models import (
    JOB_DONE,
    JOB_KIND_WATCH,
    JOB_QUEUED,
    JOB_RUNNING,
    MEDIA_JELLYFIN,
    MEDIA_RECIPE,
    MEDIA_VIDEO,
    ORIGIN_FOLLOW,
    ORIGIN_WATCH,
    SLOT_PENDING,
    WATCH_KINDS,
    WATCH_MEDIA,
    Cooldown,
    Job,
    ScheduleSlot,
    Watch,
)

MAX_COOLDOWN = timedelta(days=7)


class WatchError(ValueError):
    pass


class WatchNotFoundError(LookupError):
    pass


class WatchBusyError(RuntimeError):
    pass


def bare_host(url: str) -> str:
    """The URL's host without www. or m., lowercased."""
    host = (urlsplit(url).hostname or "").lower()
    for prefix in ("www.", "m."):
        if host.startswith(prefix):
            host = host[len(prefix) :]
    return host


def source_key(watch: Watch) -> str:
    if watch.platform:
        return watch.platform
    return bare_host(watch.url) or "unknown"


def list_watches(db: Session) -> list[Watch]:
    return list(db.scalars(select(Watch).order_by(Watch.kind, Watch.label, Watch.id)))


def get_watch(db: Session, watch_id: int) -> Watch:
    watch = db.get(Watch, watch_id)
    if watch is None:
        raise WatchNotFoundError
    return watch


def create_watch(
    db: Session,
    *,
    kind: str,
    url: str,
    name: str | None = None,
    platform: str | None = None,
    source_id: int | None = None,
    label: str | None = None,
    enabled: bool = True,
    media: str = MEDIA_VIDEO,
    origin: str = ORIGIN_WATCH,
) -> Watch:
    if kind not in WATCH_KINDS:
        raise WatchError(f"Unknown watch type {kind!r}.")
    url = _check_url(url)
    if kind in ("creator", "tag") and not (name or "").strip():
        raise WatchError(f"A {kind} watch needs a {kind} name.")
    if db.scalar(select(Watch.id).where(Watch.url == url)) is not None:
        raise WatchError("That URL is already watched.")
    if not label:
        if kind == "creator":
            label = f"@{name.strip().lstrip('@')}" if name else url
        elif kind == "tag":
            label = f"#{name.strip().lstrip('#')}" if name else url
        else:
            label = url
    watch = Watch(
        kind=kind,
        url=url,
        name=name.strip() if name else None,
        platform=platform or None,
        source_id=source_id,
        label=label[:255],
        enabled=enabled,
        media=media if media in WATCH_MEDIA else MEDIA_VIDEO,
        origin=ORIGIN_FOLLOW if origin == ORIGIN_FOLLOW else ORIGIN_WATCH,
        created_at=utcnow(),
    )
    db.add(watch)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise WatchError("That URL is already watched.") from None
    return watch


def _check_url(url: str) -> str:
    url = url.strip()
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise WatchError("Watch URLs must start with http:// or https://.")
    return url


def update_watch(
    db: Session,
    watch: Watch,
    *,
    enabled: bool | None = None,
    label: str | None = None,
    url: str | None = None,
    source: tuple[str | None, int | None] | None = None,
    media: str | None = None,
) -> Watch:
    """Turn a watch on or off, rename it, or point it at another URL.

    A new URL starts again like a new watch (the first check takes the initial
    number of videos); source is its (platform, source id), None to keep them, and
    media whether the new URL is a video or recipe site (None to keep it).
    """
    if enabled is not None:
        watch.enabled = enabled
    if label is not None:
        label = label.strip()
        if not label:
            raise WatchError("The name can't be empty.")
        watch.label = label[:255]
    if url is not None:
        url = _check_url(url)
        if url != watch.url:
            taken = db.scalar(select(Watch.id).where(Watch.url == url, Watch.id != watch.id))
            if taken is not None:
                raise WatchError("That URL is already watched.")
            if label is None and watch.label == watch.url:
                watch.label = url[:255]  # the automatic name follows the URL
            watch.url = url
            watch.initial_done = False
            if source is not None:
                watch.platform, watch.source_id = source[0] or None, source[1]
            if media in WATCH_MEDIA:
                watch.media = media
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise WatchError("That URL is already watched.") from None
    return watch


def delete_watch(db: Session, watch: Watch) -> None:
    """Remove the watch and its planned checks. Videos it found stay."""
    db.execute(delete(ScheduleSlot).where(ScheduleSlot.watch_id == watch.id))
    db.delete(watch)
    db.commit()


def active_job(db: Session, watch_id: int | None = None) -> Job | None:
    """A queued or running watch job (for one watch, or any)."""
    query = select(Job).where(Job.kind == JOB_KIND_WATCH, Job.status.in_([JOB_QUEUED, JOB_RUNNING]))
    if watch_id is not None:
        query = query.where(Job.watch_id == watch_id)
    return db.scalar(query.order_by(Job.id).limit(1))


def create_watch_job(db: Session, watch: Watch, settings: Settings) -> Job:
    """A job that checks this watch. The first check takes INITIAL_IMPORT_LIMIT videos."""
    if active_job(db, watch.id) is not None:
        raise WatchBusyError("This watch is already being checked.")
    if watch.media in (MEDIA_RECIPE, MEDIA_JELLYFIN):
        # The recipe runner picks its own limit (whole catalogue first, then new ones).
        limit = None
    else:
        limit = settings.watch_check_limit if watch.initial_done else settings.default_import_limit
    job = Job(
        kind=JOB_KIND_WATCH,
        url=watch.url,
        max_items=limit,
        media=watch.media,
        platform=watch.platform,
        watch_id=watch.id,
        origin=ORIGIN_FOLLOW if watch.origin == ORIGIN_FOLLOW else ORIGIN_WATCH,
        status=JOB_QUEUED,
        created_at=utcnow(),
    )
    db.add(job)
    db.commit()
    return job


# --- cooldowns -------------------------------------------------------------------------


def cooldown_for(db: Session, key: str, now: datetime | None = None) -> Cooldown | None:
    """The cooldown if the source is cooling down right now, else None."""
    now = now or utcnow()
    row = db.get(Cooldown, key)
    if row is None or row.until is None or row.until <= now:
        return None
    return row


def active_cooldowns(db: Session, now: datetime | None = None) -> list[Cooldown]:
    now = now or utcnow()
    return list(db.scalars(select(Cooldown).where(Cooldown.until > now).order_by(Cooldown.until)))


def strike(
    db: Session, key: str, reason: str, settings: Settings, now: datetime | None = None
) -> Cooldown:
    """Start (or double) a source's cooldown. No commit."""
    now = now or utcnow()
    row = db.get(Cooldown, key)
    if row is None:
        row = Cooldown(source_key=key, strikes=0)
        db.add(row)
    row.strikes = (row.strikes or 0) + 1
    length = timedelta(hours=settings.cooldown_hours) * (2 ** (row.strikes - 1))
    row.until = now + min(length, MAX_COOLDOWN)
    row.reason = reason[:2000]
    row.updated_at = now
    return row


def clear_strikes(db: Session, key: str) -> None:
    """A successful check: the next rate limit starts from the base cooldown again."""
    row = db.get(Cooldown, key)
    if row is not None and row.strikes:
        row.strikes = 0
        row.until = None
        row.updated_at = utcnow()


def reset_cooldown(db: Session, key: str) -> bool:
    """Forget a source's rate-limit cooldown and strikes (admin 'Reset'). True if it had one."""
    row = db.get(Cooldown, key)
    if row is None:
        return False
    db.delete(row)
    db.commit()
    return True


def record_result(db: Session, job: Job, settings: Settings, *, rate_limited: bool = False) -> None:
    """After a watch job: update the watch, cooldowns and today's schedule. No commit."""
    from app.services import schedule  # schedule imports this module

    watch = db.get(Watch, job.watch_id) if job.watch_id is not None else None
    if watch is not None:
        watch.last_checked_at = job.finished_at or utcnow()
        watch.last_status = job.status
        watch.last_error = job.error
        watch.last_found = job.found
        watch.last_new = job.new
        watch.last_job_id = job.id
        watch.total_new = (watch.total_new or 0) + job.new
        key = source_key(watch)
        if job.status == JOB_DONE:
            watch.initial_done = True
            clear_strikes(db, key)
        elif rate_limited:
            strike(db, key, job.error or "Rate limited.", settings)
    schedule.mark_job_finished(db, job)


def pending_slot(db: Session, watch_id: int) -> ScheduleSlot | None:
    return db.scalar(
        select(ScheduleSlot)
        .where(ScheduleSlot.watch_id == watch_id, ScheduleSlot.status == SLOT_PENDING)
        .order_by(ScheduleSlot.run_at)
        .limit(1)
    )
