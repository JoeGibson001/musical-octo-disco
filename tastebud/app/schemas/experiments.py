"""Schemas for experimental features (CLAUDE.md section 19)."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.schemas.feed import ObsessionOut
from app.services.experiments import SETTINGS, limit

TimerStateName = Literal["off", "needs_timer", "running", "cooldown"]


def _int(field: str) -> object:
    low, high = limit(field)
    return Annotated[int | None, Field(default=None, ge=low, le=high)]


def _float(field: str) -> object:
    low, high = limit(field)
    return Annotated[float | None, Field(default=None, ge=low, le=high)]


class RestMessageOut(BaseModel):
    """A heading and message for timed mode's "Time's up" screen."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    title: str
    body: str


class RestMessageIn(BaseModel):
    title: str = Field(max_length=200)
    body: str = Field(max_length=500)


class RestMessagePatch(BaseModel):
    title: str | None = Field(default=None, max_length=200)
    body: str | None = Field(default=None, max_length=500)


class ExperimentsOut(BaseModel):
    timed_enabled: bool
    timer_max_minutes: int
    cooldown_minutes: int
    shrink_enabled: bool
    shrink_rate: float
    shrink_restore_minutes: int
    fade_enabled: bool
    fade_rate: float
    fade_restore_minutes: int
    cook_enabled: bool
    cook_every: int
    allowance_enabled: bool
    allowance_daily: int
    friction_enabled: bool
    friction_after: int
    friction_step: float
    obsession_enabled: bool
    obsession_every: int
    obsession_hours: int  # 0: until midnight
    deeper_enabled: bool
    deeper_minutes: int
    fast_enabled: bool
    fast_seconds: int
    fast_glide: bool
    # Go deeper's mood (its name too), and how much of the feed it has right now.
    deeper_mood_id: int | None = None
    deeper_mood_name: str | None = None
    deeper_share: float = 0.0
    # The obsession running now (the only creator until `until`), if there is one.
    obsession: ObsessionOut | None = None
    # Timed mode right now. until: when the running timer (or the cooldown) ends.
    state: TimerStateName
    until: datetime | None
    # True while a timer or its cooldown runs: timed mode can't be changed.
    locked: bool
    # Today's allowance (when it's on): new items used, and when it starts again.
    allowance_used: int | None = None
    allowance_resets_at: datetime | None = None
    allowance_locked: bool = False
    # The server's clock, so the app can count down without trusting the phone's.
    now: datetime
    # What the "Time's up" screen picks from at random (super admins edit them).
    rest_messages: list[RestMessageOut] = []
    # Each number setting's lowest and highest value.
    limits: dict[str, list[float]] = {
        name: [low, high] for name, (_d, low, high) in SETTINGS.items() if low is not None
    }


class ExperimentsIn(BaseModel):
    timed_enabled: bool | None = None
    timer_max_minutes: _int("timer_max_minutes")  # type: ignore[valid-type]
    cooldown_minutes: _int("cooldown_minutes")  # type: ignore[valid-type]
    shrink_enabled: bool | None = None
    shrink_rate: _float("shrink_rate")  # type: ignore[valid-type]
    shrink_restore_minutes: _int("shrink_restore_minutes")  # type: ignore[valid-type]
    fade_enabled: bool | None = None
    fade_rate: _float("fade_rate")  # type: ignore[valid-type]
    fade_restore_minutes: _int("fade_restore_minutes")  # type: ignore[valid-type]
    cook_enabled: bool | None = None
    cook_every: _int("cook_every")  # type: ignore[valid-type]
    allowance_enabled: bool | None = None
    allowance_daily: _int("allowance_daily")  # type: ignore[valid-type]
    friction_enabled: bool | None = None
    friction_after: _int("friction_after")  # type: ignore[valid-type]
    friction_step: _float("friction_step")  # type: ignore[valid-type]
    obsession_enabled: bool | None = None
    obsession_every: _int("obsession_every")  # type: ignore[valid-type]
    obsession_hours: _int("obsession_hours")  # type: ignore[valid-type]
    deeper_enabled: bool | None = None
    deeper_minutes: _int("deeper_minutes")  # type: ignore[valid-type]
    deeper_mood_id: int | None = None
    fast_enabled: bool | None = None
    fast_seconds: _int("fast_seconds")  # type: ignore[valid-type]
    fast_glide: bool | None = None


class TimerIn(BaseModel):
    minutes: int = Field(ge=1, le=limit("timer_max_minutes")[1])


class CookIn(BaseModel):
    kind: Literal["video", "recipe"]
    id: int


class CookOut(BaseModel):
    collection_id: int
    name: str


class ObsessionIn(BaseModel):
    """The creator of a liked video, or a past obsession picked again."""

    video_id: int | None = None
    creator_id: int | None = None
    # From a video's info sheet: how long (0: until midnight), instead of obsession_hours.
    hours: int | None = Field(default=None, ge=0, le=24)

    @model_validator(mode="after")
    def _one(self) -> ObsessionIn:
        if (self.video_id is None) == (self.creator_id is None):
            raise ValueError("Give a video_id or a creator_id.")
        return self


class PastObsessionOut(BaseModel):
    """A creator this user picked in obsession mode before, and how many times."""

    creator_id: int
    name: str
    avatar_url: str
    thumb_url: str | None
    times: int
    last_at: datetime
