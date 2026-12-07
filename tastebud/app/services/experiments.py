"""Experimental features (CLAUDE.md section 19), turned on per account by an admin.

Timed mode: content (feeds, videos, recipes and their pictures) only loads while a
timer the user set is running. When it runs out a cooldown starts, and nothing loads
until it ends; then the next visit asks for a new timer. While a timer or its cooldown
is running the timed mode settings are locked, so it can't be switched off half-way.

Shrinking videos: the settings live here; the front end keeps the progress.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy.orm import Session

from app.db import utcnow
from app.models import ExperimentSettings, User

STATE_OFF = "off"  # timed mode isn't on: nothing is blocked
STATE_NEEDS_TIMER = "needs_timer"  # on, but no timer yet: set one to watch
STATE_RUNNING = "running"  # a timer is running
STATE_COOLDOWN = "cooldown"  # the timer ran out: nothing until the cooldown ends

# Limits for the settings (the API checks them too).
MAX_TIMER_MINUTES = 240
MAX_COOLDOWN_MINUTES = 1440
MIN_SHRINK_RATE = 0.1
MAX_SHRINK_RATE = 10.0
MAX_RESTORE_MINUTES = 120

TIMED_FIELDS = ("timed_enabled", "timer_max_minutes", "cooldown_minutes")
SHRINK_FIELDS = ("shrink_enabled", "shrink_rate", "shrink_restore_minutes")


class ExperimentError(ValueError):
    pass


class NotAllowedError(ExperimentError):
    pass


class LockedError(ExperimentError):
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


def get_settings(db: Session, user: User) -> ExperimentSettings:
    """The user's settings (a new, unsaved row with the defaults if they have none)."""
    row = db.get(ExperimentSettings, user.id)
    if row is None:
        row = ExperimentSettings(
            user_id=user.id,
            timed_enabled=False,
            timer_max_minutes=30,
            cooldown_minutes=60,
            shrink_enabled=False,
            shrink_rate=1.0,
            shrink_restore_minutes=10,
        )
    return row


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


def update(
    db: Session, user: User, now: datetime | None = None, **changes: object
) -> ExperimentSettings:
    """Change settings (None means unchanged). Timed mode is locked while a timer or
    its cooldown runs."""
    if not user.experimental:
        raise NotAllowedError("Experimental features aren't on for your account.")
    row = get_settings(db, user)
    changes = {k: v for k, v in changes.items() if v is not None}
    state = timer_state(user, row, now)
    if state.locked and any(
        changes.get(f, getattr(row, f)) != getattr(row, f) for f in TIMED_FIELDS
    ):
        raise LockedError("Timed mode can't be changed until the timer and its cooldown are over.")
    for field, value in changes.items():
        if field not in TIMED_FIELDS + SHRINK_FIELDS:
            raise ExperimentError(f"Unknown setting: {field}")
        setattr(row, field, value)
    if row.timer_max_minutes < 1 or row.timer_max_minutes > MAX_TIMER_MINUTES:
        raise ExperimentError(f"The longest timer must be 1 to {MAX_TIMER_MINUTES} minutes.")
    if row.cooldown_minutes < 0 or row.cooldown_minutes > MAX_COOLDOWN_MINUTES:
        raise ExperimentError(f"The cooldown must be 0 to {MAX_COOLDOWN_MINUTES} minutes.")
    if not MIN_SHRINK_RATE <= row.shrink_rate <= MAX_SHRINK_RATE:
        raise ExperimentError(
            f"The shrink rate must be {MIN_SHRINK_RATE} to {MAX_SHRINK_RATE:g}% a minute."
        )
    if row.shrink_restore_minutes < 1 or row.shrink_restore_minutes > MAX_RESTORE_MINUTES:
        raise ExperimentError(f"The restore time must be 1 to {MAX_RESTORE_MINUTES} minutes.")
    if not row.timed_enabled:
        # Off: forget any old timer, so turning it on again starts fresh.
        row.timer_ends_at = None
        row.cooldown_ends_at = None
    db.add(row)
    db.commit()
    return row


def start_timer(
    db: Session, user: User, minutes: int, now: datetime | None = None
) -> ExperimentSettings:
    """Start a timer of up to the user's longest timer. The cooldown follows it."""
    if not user.experimental:
        raise NotAllowedError("Experimental features aren't on for your account.")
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
