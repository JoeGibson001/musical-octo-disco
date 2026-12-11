"""Schemas for picks: Movies and TV, Date ideas (CLAUDE.md section 22)."""

from __future__ import annotations

import json
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

from app.models import DateArea, DateTrip, Pick
from app.schemas.recipes import LinkedUserRef

PickKind = Literal["watch", "date"]
ISO_DATE = r"^\d{4}-\d{2}-\d{2}$"


class PickIn(BaseModel):
    """What the importer registers (POST /internal/picks)."""

    platform: str = Field(min_length=1, max_length=64)
    external_id: str = Field(min_length=1, max_length=255)
    kind: PickKind
    title: str = Field(min_length=1, max_length=2000)
    subtitle: str = ""
    description: str = ""
    url: str = Field(default="", max_length=2048)
    thumb_path: str | None = None
    metadata_path: str | None = None
    info: dict[str, Any] = {}
    tags: list[str] = []
    rating: float | None = None
    area_key: str | None = Field(default=None, max_length=200)
    starts_on: str | None = Field(default=None, pattern=ISO_DATE)
    ends_on: str | None = Field(default=None, pattern=ISO_DATE)


class PickRegisteredOut(BaseModel):
    id: int
    created: bool


class PresentIn(BaseModel):
    platform: str = Field(min_length=1, max_length=64)
    external_ids: list[str] = Field(max_length=200_000)


class PresentOut(BaseModel):
    gone: int
    back: int


class SourceCredentialsOut(BaseModel):
    """For the importer only: where a Jellyfin server is and its API key."""

    platform: str
    base_url: str
    link_url: str
    api_key: str | None
    use_proxy: bool


class PickOut(BaseModel):
    id: int
    kind: PickKind
    title: str
    subtitle: str
    description: str
    url: str | None
    source: str
    thumb_url: str | None
    info: dict[str, Any]
    tags: list[str]
    rating: float | None
    starts_on: str | None
    ends_on: str | None
    verdict: Literal["like", "dislike"] | None = None

    @classmethod
    def build(cls, pick: Pick, verdict: str | None) -> PickOut:
        try:
            info = json.loads(pick.info or "{}")
        except ValueError:
            info = {}
        return cls(
            id=pick.id,
            kind=pick.kind,  # type: ignore[arg-type]
            title=pick.title,
            subtitle=pick.subtitle,
            description=pick.description,
            url=(pick.url or None) if pick.source.show_links else None,
            source=pick.source.name,
            thumb_url=f"/media/pick-thumbs/{pick.id}" if pick.thumb_path else None,
            info=info if isinstance(info, dict) else {},
            tags=[t.name for t in pick.tags if not t.is_hidden],
            rating=pick.rating,
            starts_on=pick.starts_on,
            ends_on=pick.ends_on,
            verdict=verdict,  # type: ignore[arg-type]
        )


class TripOut(BaseModel):
    id: int
    place: str
    starts_on: str
    ends_on: str
    mine: bool
    by: str | None  # the linked account's name, for theirs

    @classmethod
    def build(cls, trip: DateTrip, viewer_id: int, names: dict[int, str]) -> TripOut:
        return cls(
            id=trip.id,
            place=trip.area.label,
            starts_on=trip.starts_on,
            ends_on=trip.ends_on,
            mine=trip.user_id == viewer_id,
            by=None if trip.user_id == viewer_id else names.get(trip.user_id),
        )


class PickFeedOut(BaseModel):
    kind: PickKind
    items: list[PickOut]
    more: bool
    title: str | None = None
    # Date ideas: your home area (None: not set yet), the homes of linked accounts, trips,
    # and whether research is on.
    home: str | None = None
    partner_homes: list[str] = []
    trips: list[TripOut] = []
    researching: bool = False


class VerdictOut(BaseModel):
    id: int
    verdict: Literal["like", "dislike"] | None
    matches: list[LinkedUserRef] = []


class HomeIn(BaseModel):
    place: str = Field(max_length=500)


class TripIn(BaseModel):
    place: str = Field(max_length=500)
    starts_on: str = Field(pattern=ISO_DATE)
    ends_on: str = Field(pattern=ISO_DATE)


class DateSetupOut(BaseModel):
    home: str | None
    partner_homes: list[str]
    trips: list[TripOut]
    researching: bool


class LinkPicksOut(BaseModel):
    kind: PickKind
    label: str
    both_like: int
    to_try: int


# --- admin -------------------------------------------------------------------------------


class ResearchSettingsIO(BaseModel):
    enabled: bool | None = None
    ideas_per_run: int | None = None
    monthly_cap: int | None = None
    weekly_refresh: bool | None = None
    more_when_out: bool | None = None
    refresh_days: int | None = None
    user_daily: int | None = None


class ResearchSpendOut(BaseModel):
    spent: float  # US$ this month (Sydney)
    typical_run: float


class AreaOut(BaseModel):
    id: int
    place: str
    homes: int
    trips: int
    ideas: int
    last_requested_at: datetime | None

    @classmethod
    def build(cls, area: DateArea, homes: int, trips: int, ideas: int) -> AreaOut:
        return cls(
            id=area.id,
            place=area.label,
            homes=homes,
            trips=trips,
            ideas=ideas,
            last_requested_at=area.last_requested_at,
        )


class ResearchRunOut(BaseModel):
    id: int
    place: str | None
    reason: str
    job_id: int | None
    error: str | None
    requested_at: datetime


class DatesAdminOut(BaseModel):
    settings: ResearchSettingsIO
    claude_ready: bool | None  # None: the importer couldn't be asked
    spend: ResearchSpendOut | None = None
    areas: list[AreaOut]
    runs: list[ResearchRunOut]
