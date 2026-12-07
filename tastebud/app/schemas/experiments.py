"""Schemas for experimental features (CLAUDE.md section 19)."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

from app.services.experiments import (
    MAX_COOLDOWN_MINUTES,
    MAX_RESTORE_MINUTES,
    MAX_SHRINK_RATE,
    MAX_TIMER_MINUTES,
    MIN_SHRINK_RATE,
)

TimerStateName = Literal["off", "needs_timer", "running", "cooldown"]


class ExperimentsOut(BaseModel):
    timed_enabled: bool
    timer_max_minutes: int
    cooldown_minutes: int
    shrink_enabled: bool
    shrink_rate: float
    shrink_restore_minutes: int
    # Timed mode right now. until: when the running timer (or the cooldown) ends.
    state: TimerStateName
    until: datetime | None
    # True while a timer or its cooldown runs: timed mode can't be changed.
    locked: bool
    # The server's clock, so the app can count down without trusting the phone's.
    now: datetime
    limits: dict[str, float] = {
        "timer_max_minutes": MAX_TIMER_MINUTES,
        "cooldown_minutes": MAX_COOLDOWN_MINUTES,
        "shrink_rate_min": MIN_SHRINK_RATE,
        "shrink_rate_max": MAX_SHRINK_RATE,
        "shrink_restore_minutes": MAX_RESTORE_MINUTES,
    }


class ExperimentsIn(BaseModel):
    timed_enabled: bool | None = None
    timer_max_minutes: int | None = Field(default=None, ge=1, le=MAX_TIMER_MINUTES)
    cooldown_minutes: int | None = Field(default=None, ge=0, le=MAX_COOLDOWN_MINUTES)
    shrink_enabled: bool | None = None
    shrink_rate: float | None = Field(default=None, ge=MIN_SHRINK_RATE, le=MAX_SHRINK_RATE)
    shrink_restore_minutes: int | None = Field(default=None, ge=1, le=MAX_RESTORE_MINUTES)


class TimerIn(BaseModel):
    minutes: int = Field(ge=1, le=MAX_TIMER_MINUTES)
