"""When to research date ideas, and the admin settings for it (CLAUDE.md section 22).

The research itself runs in the importer (Claude API with web search). Tastebud asks for
a run: weekly for each area in use, when someone has judged nearly all their ideas (at
most a few a day per account), and for every new trip.
"""

from __future__ import annotations

import logging
from dataclasses import asdict, dataclass, fields
from datetime import datetime, time, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db import utcnow
from app.models import (
    PICK_DATE,
    AppSetting,
    DateArea,
    DateHome,
    DateResearch,
    DateTrip,
    Pick,
    User,
)
from app.services import picks
from app.services.experiments import TIME_ZONE
from app.services.importer_client import ImporterClient, ImporterError
from app.services.sources import get_source_by_platform

log = logging.getLogger(__name__)

DATE_PLATFORM = "dateideas"
# Ask again when fewer than this many ideas are left to judge.
LOW_WATER = 5
# Don't ask twice for the same area within this long (a run takes minutes).
MIN_GAP = timedelta(hours=6)
# A run usually takes a few minutes; after this long without results it has failed.
RESEARCH_WINDOW = timedelta(minutes=30)

# reasons
WEEKLY = "weekly"
MORE = "more"
TRIP = "trip"
ADMIN = "admin"
AREA = "area"  # someone set an area nobody had researched lately


@dataclass
class ResearchSettings:
    enabled: bool = True
    ideas_per_run: int = 20
    # Most a month on Claude research, US$ (the importer refuses runs past it). 0 = none.
    monthly_cap: int = 5
    # Off by default (Joe, 11 Dec 2026): each place is researched once, 20 ideas.
    weekly_refresh: bool = False
    more_when_out: bool = False
    refresh_days: int = 7
    user_daily: int = 3


LIMITS = {
    "ideas_per_run": (5, 40),
    "monthly_cap": (0, 500),
    "refresh_days": (1, 60),
    "user_daily": (0, 20),
}
SWITCHES = ("enabled", "weekly_refresh", "more_when_out")
_PREFIX = "dates."


def get_settings(db: Session) -> ResearchSettings:
    stored = {
        row.key.removeprefix(_PREFIX): row.value
        for row in db.scalars(select(AppSetting).where(AppSetting.key.like(f"{_PREFIX}%")))
    }
    out = ResearchSettings()
    for field in fields(ResearchSettings):
        raw = stored.get(field.name)
        if raw is None:
            continue
        try:
            value = raw == "1" if field.type in (bool, "bool") else int(raw)
        except ValueError:
            continue
        setattr(out, field.name, value)
    return out


def save_settings(db: Session, **changes: object) -> ResearchSettings:
    current = get_settings(db)
    for name, value in changes.items():
        if value is None:
            continue
        if name not in LIMITS and name not in SWITCHES:
            raise picks.PickError(f"Unknown setting {name!r}.")
        if isinstance(value, bool):
            stored = "1" if value else "0"
        else:
            low, high = LIMITS[name]
            if not isinstance(value, int) or not low <= value <= high:
                raise picks.PickError(f"{name.replace('_', ' ').capitalize()}: {low} to {high}.")
            stored = str(value)
        row = db.get(AppSetting, _PREFIX + name)
        if row is None:
            db.add(AppSetting(key=_PREFIX + name, value=stored))
        else:
            row.value = stored
        setattr(current, name, value)
    db.commit()
    return current


def settings_dict(settings: ResearchSettings) -> dict[str, object]:
    return asdict(settings)


def _day_start(now: datetime) -> datetime:
    local = now.astimezone(TIME_ZONE)
    return datetime.combine(local.date(), time(), tzinfo=TIME_ZONE)


def runs_today(db: Session, user_id: int, now: datetime | None = None) -> int:
    start = _day_start(now or utcnow())
    return (
        db.scalar(
            select(func.count())
            .select_from(DateResearch)
            .where(DateResearch.user_id == user_id, DateResearch.requested_at >= start)
        )
        or 0
    )


def _request(
    db: Session,
    importer: ImporterClient,
    area: DateArea,
    *,
    reason: str,
    user: User | None = None,
    trip: DateTrip | None = None,
) -> DateResearch:
    """Ask the importer for a research run. Failures are recorded, not raised."""
    settings = get_settings(db)
    now = utcnow()
    row = DateResearch(
        area_id=area.id,
        trip_id=trip.id if trip else None,
        user_id=user.id if user else None,
        reason=reason,
        requested_at=now,
    )
    db.add(row)
    area.last_requested_at = now
    if trip is not None:
        trip.last_requested_at = now
    body = {
        "platform": DATE_PLATFORM,
        "area_key": area.key,
        "place": area.label,
        "starts_on": trip.starts_on if trip else None,
        "ends_on": trip.ends_on if trip else None,
        "count": settings.ideas_per_run,
        "avoid": picks.known_titles(db, area.id),
        "today": picks.today().isoformat(),
        "requested_by": user.username if user else None,
        "monthly_cap": settings.monthly_cap,
    }
    try:
        job = importer.start_research(body)
        row.job_id = job.get("id")
        area.last_job_id = row.job_id
        if trip is not None:
            trip.last_job_id = row.job_id
    except ImporterError as exc:
        row.error = str(exc.detail)[:500]
        log.warning("Date idea research for %s not started: %s", area.label, exc.detail)
    db.commit()
    return row


def available(db: Session) -> bool:
    """Research is on and the date ideas source exists and is enabled."""
    source = get_source_by_platform(db, DATE_PLATFORM)
    return bool(source and source.is_enabled and get_settings(db).enabled)


def _recent(when: datetime | None, gap: timedelta, now: datetime) -> bool:
    return when is not None and now - when < gap


def maybe_more(
    db: Session, importer: ImporterClient, user: User, trip: DateTrip | None = None
) -> DateResearch | None:
    """Someone is running out of ideas (home area, or a trip): ask for more, within the
    account's daily limit and not while a run for that place is probably still going."""
    if not available(db) or not get_settings(db).more_when_out:
        return None
    if picks.remaining(db, user, PICK_DATE, trip) >= LOW_WATER:
        return None
    now = utcnow()
    if trip is not None:
        area, when = trip.area, trip.last_requested_at
    else:
        home = picks.home_of(db, user.id)
        if home is None:
            return None
        area, when = home.area, home.area.last_requested_at
    if _recent(when, MIN_GAP, now):
        return None
    if runs_today(db, user.id, now) >= get_settings(db).user_daily:
        return None
    return _request(db, importer, area, reason=MORE if trip is None else TRIP, user=user, trip=trip)


def for_new_home(db: Session, importer: ImporterClient, user: User) -> DateResearch | None:
    """A place nobody has ideas for yet gets one run straight away. Someone else setting
    the same place shares its ideas instead of starting another run."""
    home = picks.home_of(db, user.id)
    if home is None or not available(db):
        return None
    if has_ideas(db, home.area_id) or researching(db, home.area_id, home.area.last_requested_at):
        return None
    if runs_today(db, user.id) >= max(1, get_settings(db).user_daily):
        return None
    return _request(db, importer, home.area, reason=AREA, user=user)


def for_new_trip(
    db: Session, importer: ImporterClient, user: User, trip: DateTrip
) -> DateResearch | None:
    """Every new trip gets a run for its place and dates (not counted in the daily limit)."""
    if not available(db):
        return None
    return _request(db, importer, trip.area, reason=TRIP, user=user, trip=trip)


def weekly(db: Session, importer: ImporterClient) -> int:
    """Areas someone calls home, and upcoming trips, researched again every refresh_days.
    Run by the background task; returns how many runs it asked for."""
    settings = get_settings(db)
    if not available(db) or not settings.weekly_refresh:
        return 0
    now = utcnow()
    gap = timedelta(days=settings.refresh_days)
    count = 0
    area_ids = set(db.scalars(select(DateHome.area_id)))
    for area in db.scalars(select(DateArea).where(DateArea.id.in_(area_ids))):
        if not _recent(area.last_requested_at, gap, now):
            _request(db, importer, area, reason=WEEKLY)
            count += 1
    upcoming = db.scalars(select(DateTrip).where(DateTrip.ends_on >= picks.soon()))
    for trip in upcoming:
        if not _recent(trip.last_requested_at, gap, now):
            _request(db, importer, trip.area, reason=WEEKLY, trip=trip)
            count += 1
    return count


def run_now(db: Session, importer: ImporterClient, area: DateArea, actor: User) -> DateResearch:
    """An admin asks for a run for an area now."""
    return _request(db, importer, area, reason=ADMIN, user=None if actor.is_admin else actor)


def recent_runs(db: Session, limit: int = 30) -> list[tuple[DateResearch, DateArea | None]]:
    rows = list(
        db.scalars(select(DateResearch).order_by(DateResearch.requested_at.desc()).limit(limit))
    )
    return [(row, db.get(DateArea, row.area_id)) for row in rows]


def areas_in_use(db: Session) -> list[tuple[DateArea, int, int]]:
    """Every area with how many homes and upcoming trips use it, for the admin page."""
    homes = dict(
        db.execute(select(DateHome.area_id, func.count()).group_by(DateHome.area_id)).tuples().all()
    )
    trips = dict(
        db.execute(
            select(DateTrip.area_id, func.count())
            .where(DateTrip.ends_on >= picks.soon())
            .group_by(DateTrip.area_id)
        )
        .tuples()
        .all()
    )
    ids = set(homes) | set(trips)
    areas = db.scalars(select(DateArea).where(DateArea.id.in_(ids)).order_by(DateArea.label))
    return [(a, homes.get(a.id, 0), trips.get(a.id, 0)) for a in areas]


def researching(db: Session, area_id: int, since: datetime | None) -> bool:
    """A run asked for at `since` is still going: recent, and none of the area's ideas
    has arrived or changed since (each run registers its ideas together at the end)."""
    if since is None or utcnow() - since > RESEARCH_WINDOW or not available(db):
        return False
    arrived = db.scalar(
        select(func.count())
        .select_from(Pick)
        .where(Pick.area_id == area_id, Pick.updated_at >= since)
    )
    return not arrived


def has_ideas(db: Session, area_id: int) -> bool:
    return bool(
        db.scalar(
            select(func.count())
            .select_from(Pick)
            .where(Pick.area_id == area_id, Pick.kind == PICK_DATE)
        )
    )
