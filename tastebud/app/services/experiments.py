"""Experimental features (CLAUDE.md section 19), turned on per account by an admin.

Timed mode: content (feeds, videos, recipes and their pictures) only loads while a
timer the user set is running. When it runs out a cooldown starts, and nothing loads
until it ends; then the next visit asks for a new timer. While a timer or its cooldown
is running the timed mode settings are locked, so it can't be switched off half-way.

Daily allowance: the main video and recipe feeds give out at most this many new items a
day (Australia/Sydney days). Counted: videos first watched or judged today, and recipes
judged today. Once it's used up, the allowance settings are locked until tomorrow.

Cook one: after every few likes the app asks which one you'll cook; the pick goes into
a "To cook" collection (made when first needed).

Shrinking videos, fading colour and growing friction: the settings live here; the
front end does the rest.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db import utcnow
from app.models import (
    COLLECTION_CUSTOM,
    Collection,
    ExperimentSettings,
    RecipeVerdict,
    User,
    Verdict,
    View,
)
from app.services import collections

STATE_OFF = "off"  # timed mode isn't on: nothing is blocked
STATE_NEEDS_TIMER = "needs_timer"  # on, but no timer yet: set one to watch
STATE_RUNNING = "running"  # a timer is running
STATE_COOLDOWN = "cooldown"  # the timer ran out: nothing until the cooldown ends

TIME_ZONE = ZoneInfo("Australia/Sydney")
TO_COOK = "To cook"

# Every setting: (default, lowest, highest). Booleans have no range.
SETTINGS: dict[str, tuple[float | bool, float | None, float | None]] = {
    "timed_enabled": (False, None, None),
    "timer_max_minutes": (30, 1, 240),
    "cooldown_minutes": (60, 0, 1440),
    "shrink_enabled": (False, None, None),
    "shrink_rate": (1.0, 0.1, 10.0),
    "shrink_restore_minutes": (10, 1, 120),
    "fade_enabled": (False, None, None),
    "fade_rate": (2.0, 0.1, 20.0),
    "fade_restore_minutes": (10, 1, 120),
    "cook_enabled": (False, None, None),
    "cook_every": (5, 2, 20),
    "allowance_enabled": (False, None, None),
    "allowance_daily": (40, 5, 500),
    "friction_enabled": (False, None, None),
    "friction_after": (20, 1, 500),
    "friction_step": (0.5, 0.1, 3.0),
}
LABELS = {
    "timer_max_minutes": "The longest timer",
    "cooldown_minutes": "The cooldown",
    "shrink_rate": "The shrink rate",
    "shrink_restore_minutes": "The time to grow back",
    "fade_rate": "The fade rate",
    "fade_restore_minutes": "The time for colour to come back",
    "cook_every": "The number of likes",
    "allowance_daily": "The daily allowance",
    "friction_after": "The number of items before slowing down",
    "friction_step": "The extra wait",
}
TIMED_FIELDS = ("timed_enabled", "timer_max_minutes", "cooldown_minutes")
ALLOWANCE_FIELDS = ("allowance_enabled", "allowance_daily")


def limit(field: str) -> tuple[float, float]:
    _default, low, high = SETTINGS[field]
    assert low is not None and high is not None
    return low, high


class ExperimentError(ValueError):
    pass


class NotAllowedError(ExperimentError):
    pass


class LockedError(ExperimentError):
    pass


class NotFoundError(LookupError):
    pass


@dataclass(frozen=True)
class TimerState:
    state: str
    until: datetime | None = None  # when the timer or the cooldown ends

    @property
    def locked(self) -> bool:
        return self.state in (STATE_RUNNING, STATE_COOLDOWN)

    @property
    def blocks(self) -> bool:
        return self.state in (STATE_NEEDS_TIMER, STATE_COOLDOWN)


@dataclass(frozen=True)
class Allowance:
    daily: int
    used: int
    resets_at: datetime  # the next midnight in Sydney, in UTC

    @property
    def remaining(self) -> int:
        return max(0, self.daily - self.used)

    @property
    def used_up(self) -> bool:
        return self.used >= self.daily


def _allowed(user: User) -> None:
    if not user.experimental:
        raise NotAllowedError("Experimental features aren't on for your account.")


def get_settings(db: Session, user: User) -> ExperimentSettings:
    """The user's settings (a new, unsaved row with the defaults if they have none)."""
    row = db.get(ExperimentSettings, user.id)
    if row is None:
        row = ExperimentSettings(
            user_id=user.id, **{name: spec[0] for name, spec in SETTINGS.items()}
        )
    return row


# --- timed mode -----------------------------------------------------------------------


def timer_state(user: User, row: ExperimentSettings, now: datetime | None = None) -> TimerState:
    if not user.experimental or not row.timed_enabled:
        return TimerState(STATE_OFF)
    now = now or utcnow()
    if row.timer_ends_at is not None and now < row.timer_ends_at:
        return TimerState(STATE_RUNNING, row.timer_ends_at)
    if row.cooldown_ends_at is not None and now < row.cooldown_ends_at:
        return TimerState(STATE_COOLDOWN, row.cooldown_ends_at)
    return TimerState(STATE_NEEDS_TIMER)


def block(db: Session, user: User | None, now: datetime | None = None) -> TimerState | None:
    """Why this viewer can't load content right now, or None if they can."""
    if user is None or not user.experimental:
        return None
    row = db.get(ExperimentSettings, user.id)
    if row is None:
        return None
    state = timer_state(user, row, now)
    return state if state.blocks else None


def start_timer(
    db: Session, user: User, minutes: int, now: datetime | None = None
) -> ExperimentSettings:
    """Start a timer of up to the user's longest timer. The cooldown follows it."""
    _allowed(user)
    row = get_settings(db, user)
    state = timer_state(user, row, now)
    if state.state == STATE_OFF:
        raise ExperimentError("Timed mode isn't on.")
    if state.state == STATE_RUNNING:
        raise LockedError("A timer is already running.")
    if state.state == STATE_COOLDOWN:
        raise LockedError("Wait for the cooldown to end.")
    if minutes < 1 or minutes > row.timer_max_minutes:
        raise ExperimentError(f"Pick 1 to {row.timer_max_minutes} minutes.")
    now = now or utcnow()
    row.timer_ends_at = now + timedelta(minutes=minutes)
    row.cooldown_ends_at = row.timer_ends_at + timedelta(minutes=row.cooldown_minutes)
    db.add(row)
    db.commit()
    return row


# --- daily allowance ----------------------------------------------------------------


def day_bounds(now: datetime) -> tuple[datetime, datetime]:
    """The start of today and of tomorrow in Sydney, as UTC."""
    local = now.astimezone(TIME_ZONE)
    start = datetime.combine(local.date(), time(), tzinfo=TIME_ZONE)
    end = datetime.combine(local.date() + timedelta(days=1), time(), tzinfo=TIME_ZONE)
    return start.astimezone(now.tzinfo), end.astimezone(now.tzinfo)


def used_today(db: Session, user_id: int, now: datetime) -> int:
    """New videos (first watched or judged today) plus recipes judged today."""
    start, _end = day_bounds(now)
    watched = select(View.video_id).where(View.user_id == user_id, View.first_viewed_at >= start)
    judged = select(Verdict.video_id).where(Verdict.user_id == user_id, Verdict.created_at >= start)
    videos = set(db.scalars(watched)) | set(db.scalars(judged))
    recipes = db.scalar(
        select(func.count())
        .select_from(RecipeVerdict)
        .where(RecipeVerdict.user_id == user_id, RecipeVerdict.created_at >= start)
    )
    return len(videos) + int(recipes or 0)


def allowance_for(
    db: Session,
    user: User | None,
    row: ExperimentSettings | None = None,
    now: datetime | None = None,
) -> Allowance | None:
    """Today's allowance, or None when it isn't on for this viewer."""
    if user is None or not user.experimental:
        return None
    row = row or db.get(ExperimentSettings, user.id)
    if row is None or not row.allowance_enabled:
        return None
    now = now or utcnow()
    return Allowance(row.allowance_daily, used_today(db, user.id, now), day_bounds(now)[1])


# --- settings ---------------------------------------------------------------------------


def update(
    db: Session, user: User, now: datetime | None = None, **changes: object
) -> ExperimentSettings:
    """Change settings (None means unchanged). Timed mode is locked while a timer or its
    cooldown runs; the allowance while today's is used up."""
    _allowed(user)
    row = get_settings(db, user)
    changes = {k: v for k, v in changes.items() if v is not None}
    unknown = set(changes) - set(SETTINGS)
    if unknown:
        raise ExperimentError(f"Unknown setting: {sorted(unknown)[0]}")

    def changing(fields: tuple[str, ...]) -> bool:
        return any(f in changes and changes[f] != getattr(row, f) for f in fields)

    if changing(TIMED_FIELDS) and timer_state(user, row, now).locked:
        raise LockedError("Timed mode can't be changed until the timer and its cooldown are over.")
    if changing(ALLOWANCE_FIELDS):
        today = allowance_for(db, user, row, now)
        if today is not None and today.used_up:
            raise LockedError("Today's allowance is used up. You can change it tomorrow.")
    for field, value in changes.items():
        _default, low, high = SETTINGS[field]
        if low is not None and high is not None and not low <= float(value) <= high:  # type: ignore[arg-type]
            raise ExperimentError(f"{LABELS[field]} must be {low:g} to {high:g}.")
        setattr(row, field, value)
    if not row.timed_enabled:
        # Off: forget any old timer, so turning it on again starts fresh.
        row.timer_ends_at = None
        row.cooldown_ends_at = None
    db.add(row)
    db.commit()
    return row


# --- cook one ---------------------------------------------------------------------------


def add_to_cook(db: Session, user: User, kind: str, item_id: int) -> Collection:
    """Put a video or recipe in the user's "To cook" collection (made if needed)."""
    from app.services import feed, recipes  # here: they import a lot

    _allowed(user)
    found = (
        feed.viewable_video(db, user, item_id)
        if kind == "video"
        else recipes.viewable_recipe(db, user, item_id)
    )
    if found is None:
        raise NotFoundError("Not found.")
    collection = db.scalar(
        select(Collection).where(
            Collection.user_id == user.id,
            Collection.kind == COLLECTION_CUSTOM,
            func.lower(Collection.name) == TO_COOK.lower(),
        )
    )
    if collection is None:
        try:
            collection = collections.create_collection(db, user.id, TO_COOK)
        except collections.CollectionError as exc:
            raise ExperimentError(str(exc)) from None
    if kind == "video":
        collections.add_by_hand(db, collection, item_id)
    else:
        collections.add_recipe_by_hand(db, collection, item_id)
    return collection


def _pending(db: Session, user_id: int, kind: str, ids: set[int]) -> int:
    """Of the items the app already has (exclude ids), how many aren't used yet."""
    if not ids:
        return 0
    if kind == "video":
        seen = set(
            db.scalars(select(View.video_id).where(View.user_id == user_id, View.video_id.in_(ids)))
        ) | set(
            db.scalars(
                select(Verdict.video_id).where(
                    Verdict.user_id == user_id, Verdict.video_id.in_(ids)
                )
            )
        )
    else:
        seen = set(
            db.scalars(
                select(RecipeVerdict.recipe_id).where(
                    RecipeVerdict.user_id == user_id, RecipeVerdict.recipe_id.in_(ids)
                )
            )
        )
    return len(ids - seen)


class AllowanceUsedUp(Exception):
    def __init__(self, today: Allowance) -> None:
        super().__init__("Today's allowance is used up.")
        self.today = today


def allowance_page(db: Session, user: User | None, kind: str, have: set[int], page: int) -> int:
    """How many items the next page of a main feed may hold. have: ids the app already
    has (they count once watched). Raises AllowanceUsedUp when there's nothing left."""
    today = allowance_for(db, user)
    if today is None or user is None:
        return page
    left = today.remaining - _pending(db, user.id, kind, have)
    if left <= 0:
        raise AllowanceUsedUp(today)
    return min(page, left)
