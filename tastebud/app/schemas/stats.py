"""The Stats screen (GET /api/v1/stats)."""

from __future__ import annotations

from datetime import date
from typing import Literal

from pydantic import BaseModel


class StatsTotals(BaseModel):
    seen: int
    watch_seconds: int
    likes: int
    dislikes: int
    video_likes: int
    video_dislikes: int
    recipe_likes: int
    recipe_dislikes: int
    recipes_judged: int
    # Likes out of everything judged, 0 to 1 (None: nothing judged).
    like_rate: float | None
    favourites: int
    # Added to your own collections.
    saved: int
    follows: int
    obsessions: int
    # Recipes you liked that a linked account likes too.
    matches: int
    active_days: int


class StatsBar(BaseModel):
    label: str
    seen: int
    likes: int
    dislikes: int
    recipes: int
    # Still to come (the rest of this week, month or year).
    future: bool


class StatsHabits(BaseModel):
    busiest_day: str | None
    busiest_hour: str | None
    streak: int
    longest_streak: int


class StatsCreator(BaseModel):
    id: int
    name: str
    handle: str | None
    avatar_url: str
    likes: int = 0
    video_likes: int = 0
    recipe_likes: int = 0
    seen: int = 0
    times: int = 0


class StatsTag(BaseModel):
    id: int
    name: str
    likes: int
    video_likes: int
    recipe_likes: int


class StatsMood(BaseModel):
    id: int
    name: str
    icon: str
    likes: int
    video_likes: int
    recipe_likes: int


class StatsLiked(BaseModel):
    kind: Literal["video", "recipe"]
    id: int
    title: str
    thumb_url: str | None
    creator_id: int | None


class StatsOut(BaseModel):
    period: Literal["week", "month", "year", "all"]
    offset: int
    label: str
    start: date
    end: date
    has_earlier: bool
    has_later: bool
    # What `previous` covers: the same stretch of "last week" and so on.
    previous_label: str | None
    videos: bool
    totals: StatsTotals
    previous: StatsTotals | None
    trend: list[StatsBar]
    habits: StatsHabits
    creators: list[StatsCreator]
    tags: list[StatsTag]
    moods: list[StatsMood]
    obsessions: list[StatsCreator]
    liked: list[StatsLiked]
    liked_collection_id: int | None
    favourites_collection_id: int | None
