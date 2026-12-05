"""The daily schedule of watch checks (CLAUDE.md section 11, "avoiding too many requests").

Every day at midnight Australia/Sydney the enabled watches are shuffled into a
new random order and spaced evenly across the 24 hours (interval = 24h / number
of watches), each start time pushed back by a little random jitter (up to 10% of
the interval). If the importer starts mid-day with no schedule yet, today's is
spread over what is left of the day.

A watch added during the day goes into the middle of the largest remaining gap.
"Check now" runs a watch at once and leaves the schedule alone.

Only one watch runs at a time: a due check waits while another watch job is
queued or running. A check whose source is cooling down after a rate limit is
skipped.
"""

from __future__ import annotations

import logging
import random
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from itertools import pairwise
from zoneinfo import ZoneInfo

from sqlalchemy import delete, select
from sqlalchemy.orm import Session, sessionmaker

from app.config import Settings
from app.db import utcnow
from app.models import (
    JOB_DONE,
    SLOT_DONE,
    SLOT_FAILED,
    SLOT_PENDING,
    SLOT_QUEUED,
    SLOT_SKIPPED,
    Job,
    ScheduleSlot,
    Watch,
)
from app.services import watches

log = logging.getLogger(__name__)

JITTER = 0.10
# After downtime several checks can be due at once; skipped ones don't count.
MAX_SLOTS_PER_TICK = 50


# --- pure planning -----------------------------------------------------------------------


def plan_day(
    watch_ids: Iterable[int],
    start: datetime,
    end: datetime,
    rng: random.Random,
    jitter: float = JITTER,
) -> list[tuple[int, datetime]]:
    """Shuffle and space evenly between start and end: [(watch_id, run_at)] in time order."""
    ids = list(watch_ids)
    if not ids or end <= start:
        return []
    rng.shuffle(ids)
    interval = (end - start) / len(ids)
    return [
        (watch_id, start + interval * i + interval * rng.uniform(0, jitter))
        for i, watch_id in enumerate(ids)
    ]


def largest_gap(times: Sequence[datetime], start: datetime, end: datetime) -> datetime:
    """The middle of the largest gap between start, the given times and end."""
    if end <= start:
        return start
    points = sorted(t for t in times if start < t < end)
    bounds = [start, *points, end]
    a, b = max(pairwise(bounds), key=lambda pair: pair[1] - pair[0])
    return a + (b - a) / 2


# --- days ---------------------------------------------------------------------------------


def local_day(now: datetime, tz: ZoneInfo) -> date:
    return now.astimezone(tz).date()


def day_bounds(day: date, tz: ZoneInfo) -> tuple[datetime, datetime]:
    """Local midnight to the next local midnight, in UTC (DST days are 23 or 25 hours)."""
    start = datetime.combine(day, time(0), tzinfo=tz)
    end = datetime.combine(day + timedelta(days=1), time(0), tzinfo=tz)
    return start.astimezone(UTC), end.astimezone(UTC)


def _tz(settings: Settings) -> ZoneInfo:
    return ZoneInfo(settings.timezone)


def build_day(
    db: Session,
    settings: Settings,
    now: datetime | None = None,
    rng: random.Random | None = None,
    *,
    from_midnight: bool = False,
) -> list[ScheduleSlot]:
    """(Re)plan today: enabled watches shuffled and spaced from now (or midnight) to midnight.

    Pending checks from earlier days are marked skipped. Commits.
    """
    now = now or utcnow()
    rng = rng or random.Random()
    tz = _tz(settings)
    day = local_day(now, tz)
    start, end = day_bounds(day, tz)
    if not from_midnight:
        start = max(start, now)
    key = day.isoformat()

    for old in db.scalars(
        select(ScheduleSlot).where(ScheduleSlot.day != key, ScheduleSlot.status == SLOT_PENDING)
    ):
        old.status = SLOT_SKIPPED
        old.note = "The day ended before it ran."
    db.execute(
        delete(ScheduleSlot).where(ScheduleSlot.day == key, ScheduleSlot.status == SLOT_PENDING)
    )
    already = select(ScheduleSlot.watch_id).where(ScheduleSlot.day == key)
    ids = list(
        db.scalars(
            select(Watch.id)
            .where(Watch.enabled.is_(True), Watch.id.not_in(already))
            .order_by(Watch.id)
        )
    )
    slots = [
        ScheduleSlot(day=key, watch_id=watch_id, run_at=run_at, status=SLOT_PENDING)
        for watch_id, run_at in plan_day(ids, start, end, rng)
    ]
    db.add_all(slots)
    db.commit()
    if slots:
        log.info("Planned %d watch check(s) for %s", len(slots), key)
    return slots


def ensure_today(db: Session, settings: Settings, now: datetime | None = None) -> bool:
    """Plan today if it hasn't been planned yet. True if it was planned now."""
    now = now or utcnow()
    key = local_day(now, _tz(settings)).isoformat()
    if db.scalar(select(ScheduleSlot.id).where(ScheduleSlot.day == key).limit(1)) is not None:
        return False
    build_day(db, settings, now)
    return True


def add_to_today(
    db: Session, settings: Settings, watch: Watch, now: datetime | None = None
) -> ScheduleSlot | None:
    """Put an enabled watch into the largest gap left today (unless it's in already). Commits."""
    now = now or utcnow()
    if not watch.enabled:
        return None
    if ensure_today(db, settings, now):
        return watches.pending_slot(db, watch.id)
    existing = watches.pending_slot(db, watch.id)
    if existing is not None:
        return existing
    tz = _tz(settings)
    day = local_day(now, tz)
    _, end = day_bounds(day, tz)
    times = list(
        db.scalars(
            select(ScheduleSlot.run_at).where(
                ScheduleSlot.day == day.isoformat(),
                ScheduleSlot.status == SLOT_PENDING,
                ScheduleSlot.run_at > now,
            )
        )
    )
    slot = ScheduleSlot(
        day=day.isoformat(),
        watch_id=watch.id,
        run_at=largest_gap(times, now, end),
        status=SLOT_PENDING,
    )
    db.add(slot)
    db.commit()
    return slot


def remove_pending(db: Session, watch_id: int) -> None:
    """Drop a watch's planned checks (it was disabled). Commits."""
    db.execute(
        delete(ScheduleSlot).where(
            ScheduleSlot.watch_id == watch_id, ScheduleSlot.status == SLOT_PENDING
        )
    )
    db.commit()


def mark_job_finished(db: Session, job: Job) -> None:
    """The slot that started this job is done (or failed). No commit."""
    slot = db.scalar(select(ScheduleSlot).where(ScheduleSlot.job_id == job.id))
    if slot is not None:
        slot.status = SLOT_DONE if job.status == JOB_DONE else SLOT_FAILED


def tick(db: Session, settings: Settings, now: datetime | None = None) -> int | None:
    """Start the next due check if nothing else is checking. Returns the new job id."""
    now = now or utcnow()
    ensure_today(db, settings, now)
    if watches.active_job(db) is not None:
        return None
    for _ in range(MAX_SLOTS_PER_TICK):
        slot = db.scalar(
            select(ScheduleSlot)
            .where(ScheduleSlot.status == SLOT_PENDING, ScheduleSlot.run_at <= now)
            .order_by(ScheduleSlot.run_at)
            .limit(1)
        )
        if slot is None:
            return None
        watch = db.get(Watch, slot.watch_id)
        if watch is None or not watch.enabled:
            slot.status = SLOT_SKIPPED
            slot.note = "The watch is turned off."
            db.commit()
            continue
        key = watches.source_key(watch)
        cooldown = watches.cooldown_for(db, key, now)
        if cooldown is not None:
            slot.status = SLOT_SKIPPED
            slot.note = f"{key} is cooling down after a rate limit."
            db.commit()
            continue
        job = watches.create_watch_job(db, watch, settings)
        slot.status = SLOT_QUEUED
        slot.job_id = job.id
        db.commit()
        return job.id
    return None


@dataclass(frozen=True)
class DayView:
    day: str
    slots: list[tuple[ScheduleSlot, Watch | None]]


def today(db: Session, settings: Settings, now: datetime | None = None) -> DayView:
    now = now or utcnow()
    ensure_today(db, settings, now)
    key = local_day(now, _tz(settings)).isoformat()
    rows = db.execute(
        select(ScheduleSlot, Watch)
        .outerjoin(Watch, Watch.id == ScheduleSlot.watch_id)
        .where(ScheduleSlot.day == key)
        .order_by(ScheduleSlot.run_at)
    )
    return DayView(day=key, slots=[(slot, watch) for slot, watch in rows])


# --- the background scheduler -------------------------------------------------------------


class Scheduler:
    """APScheduler in a background thread: a tick every few seconds plus a midnight rebuild."""

    def __init__(
        self,
        session_factory: sessionmaker[Session],
        settings: Settings,
        submit: Callable[[int], None],
    ) -> None:
        self.session_factory = session_factory
        self.settings = settings
        self.submit = submit
        self._scheduler = None

    def start(self) -> None:
        from apscheduler.schedulers.background import BackgroundScheduler

        # APScheduler logs every run at INFO; a tick every 30 seconds is just noise.
        logging.getLogger("apscheduler").setLevel(logging.WARNING)
        tz = _tz(self.settings)
        scheduler = BackgroundScheduler(timezone=tz)
        scheduler.add_job(
            self.tick,
            "interval",
            seconds=self.settings.schedule_tick_seconds,
            next_run_time=datetime.now(tz) + timedelta(seconds=5),
            max_instances=1,
            coalesce=True,
            id="tick",
        )
        scheduler.add_job(
            self.new_day, "cron", hour=0, minute=0, second=1, max_instances=1, id="new-day"
        )
        scheduler.start()
        self._scheduler = scheduler

    def stop(self) -> None:
        if self._scheduler is not None:
            self._scheduler.shutdown(wait=False)
            self._scheduler = None

    def tick(self) -> None:
        try:
            with self.session_factory() as db:
                job_id = tick(db, self.settings)
            if job_id is not None:
                self.submit(job_id)
        except Exception:
            log.exception("Schedule tick failed")

    def new_day(self) -> None:
        try:
            with self.session_factory() as db:
                build_day(db, self.settings, from_midnight=True)
        except Exception:
            log.exception("Could not plan the day")
