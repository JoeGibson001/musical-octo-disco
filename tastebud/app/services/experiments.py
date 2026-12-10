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

import logging
import math
import random
from dataclasses import dataclass
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db import utcnow
from app.models import (
    COLLECTION_CUSTOM,
    DISLIKE,
    Collection,
    Creator,
    ExperimentSettings,
    Mood,
    ObsessionCount,
    ObsessionStart,
    RecipeVerdict,
    RestMessage,
    Source,
    User,
    Verdict,
    Video,
    View,
)
from app.services import collections, sources
from app.services.importer_client import ImporterClient, ImporterError
from app.services.visibility import Rule, rule_for

log = logging.getLogger(__name__)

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
    "shrink_rate": (1.0, 0.1, 100.0),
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
    "obsession_enabled": (False, None, None),
    "obsession_every": (5, 2, 20),
    "obsession_hours": (1, 0, 24),
    "deeper_enabled": (False, None, None),
    "deeper_minutes": (30, 5, 240),
    "fast_enabled": (False, None, None),
    "fast_seconds": (1, 1, 2),
    "fast_glide": (False, None, None),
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
    "obsession_every": "The number of likes",
    "obsession_hours": "How long it lasts",
    "deeper_minutes": "The time to go all the way",
    "fast_seconds": "The clip length",
}
TIMED_FIELDS = ("timed_enabled", "timer_max_minutes", "cooldown_minutes")
ALLOWANCE_FIELDS = ("allowance_enabled", "allowance_daily")
OBSESSION_FIELDS = ("obsession_enabled", "obsession_every", "obsession_hours")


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
    mood_id = changes.pop("deeper_mood_id", None)
    if mood_id is not None:
        mood = db.get(Mood, mood_id)
        if mood is None or mood.user_id != user.id:
            raise ExperimentError("Pick one of your moods.")
        if mood_id != row.deeper_mood_id:
            row.deeper_mood_id = int(mood_id)  # type: ignore[call-overload]
            row.deeper_started_at = None  # a new mood starts from the beginning
            row.deeper_seen_at = None
    if changes.get("deeper_enabled") is True and row.deeper_mood_id is None:
        raise ExperimentError("Pick a mood for Go deeper first.")
    unknown = set(changes) - set(SETTINGS)
    if unknown:
        raise ExperimentError(f"Unknown setting: {sorted(unknown)[0]}")

    def changing(fields: tuple[str, ...]) -> bool:
        return any(f in changes and changes[f] != getattr(row, f) for f in fields)

    if changing(TIMED_FIELDS) and timer_state(user, row, now).locked:
        raise LockedError("Timed mode can't be changed until the timer and its cooldown are over.")
    if obsession_for(db, user, row, now) is not None and (
        changing(OBSESSION_FIELDS) or changes.get("cook_enabled") is True
    ):
        raise LockedError("Obsession mode can't be changed until your obsession is over.")
    if changing(ALLOWANCE_FIELDS):
        today = allowance_for(db, user, row, now)
        if today is not None and today.used_up:
            raise LockedError("Today's allowance is used up. You can change it tomorrow.")
    for field, value in changes.items():
        _default, low, high = SETTINGS[field]
        if low is not None and high is not None and not low <= float(value) <= high:  # type: ignore[arg-type]
            raise ExperimentError(f"{LABELS[field]} must be {low:g} to {high:g}.")
        setattr(row, field, value)
    # Cook one and obsession mode both ask after a few likes: only one at a time.
    if changes.get("obsession_enabled") is True:
        row.cook_enabled = False
    elif changes.get("cook_enabled") is True:
        row.obsession_enabled = False
    if not row.timed_enabled:
        # Off: forget any old timer, so turning it on again starts fresh.
        row.timer_ends_at = None
        row.cooldown_ends_at = None
    if not row.deeper_enabled:
        row.deeper_started_at = None
        row.deeper_seen_at = None
    db.add(row)
    db.commit()
    return row


# --- Go deeper ----------------------------------------------------------------------------

DEEPER_GAP = timedelta(minutes=5)  # this long away starts a new session
DEEPER_CURVE = 4.0  # how sharply it escalates (0 would be a straight line)


def deeper_share(elapsed: timedelta, minutes: float, curve: float = DEEPER_CURVE) -> float:
    """How much of the feed the mood gets after browsing this long: 0 at the start, 1
    once `minutes` have passed, escalating on the way (about 3% a quarter of the way in,
    12% half way, 36% at three quarters)."""
    x = min(1.0, max(0.0, elapsed.total_seconds() / (max(minutes, 0.01) * 60)))
    return math.expm1(curve * x) / math.expm1(curve)


@dataclass(frozen=True)
class Deeper:
    mood: Mood
    share: float  # 0..1 of the main feed
    elapsed: timedelta


def deeper_for(
    db: Session,
    user: User | None,
    row: ExperimentSettings | None = None,
    now: datetime | None = None,
    touch: bool = False,
) -> Deeper | None:
    """Go deeper right now, if it's on. touch: the user is browsing (a feed page or a
    view), so start a session if the last one went quiet, and note they're here."""
    if user is None or not user.experimental:
        return None
    row = row or db.get(ExperimentSettings, user.id)
    if row is None or not row.deeper_enabled or row.deeper_mood_id is None:
        return None
    mood = db.get(Mood, row.deeper_mood_id)
    if mood is None or mood.user_id != user.id:
        return None
    now = now or utcnow()
    quiet = row.deeper_seen_at is None or now - row.deeper_seen_at > DEEPER_GAP
    if touch:
        if quiet or row.deeper_started_at is None:
            row.deeper_started_at = now
        row.deeper_seen_at = now
        db.commit()
        quiet = False
    started = row.deeper_started_at
    elapsed = timedelta(0) if quiet or started is None else now - started
    return Deeper(mood, deeper_share(elapsed, row.deeper_minutes), elapsed)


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


# --- obsession mode ---------------------------------------------------------------------

# Fetching more of the creator: at most every FETCH_GAP, only while fewer than
# FETCH_WHEN_UNSEEN of their videos are new to the user, each fetch twice as deep as the
# last, up to MAX_DEPTH (then the feed just loops what there is).
FETCH_GAP = timedelta(minutes=3)
FETCH_WHEN_UNSEEN = 10
MAX_DEPTH = 1000
LOOP_GAP = 5  # when looping, don't repeat any of the last few videos


@dataclass(frozen=True)
class Obsession:
    creator: Creator
    until: datetime


def obsession_for(
    db: Session,
    user: User | None,
    row: ExperimentSettings | None = None,
    now: datetime | None = None,
) -> Obsession | None:
    """The creator this user is obsessed with today, or None."""
    if user is None or not user.experimental:
        return None
    row = row or db.get(ExperimentSettings, user.id)
    if row is None or row.obsession_creator_id is None or row.obsession_until is None:
        return None
    if (now or utcnow()) >= row.obsession_until:
        return None
    creator = db.get(Creator, row.obsession_creator_id)
    return Obsession(creator, row.obsession_until) if creator is not None else None


def obsession_end(row: ExperimentSettings, now: datetime, hours: int | None = None) -> datetime:
    """When an obsession picked now ends: `hours` (or obsession_hours) from now, or
    midnight with 0."""
    if hours is None:
        hours = row.obsession_hours if row.obsession_hours is not None else 1
    return now + timedelta(hours=hours) if hours > 0 else day_bounds(now)[1]


def start_obsession(
    db: Session,
    user: User,
    video_id: int | None = None,
    creator_id: int | None = None,
    now: datetime | None = None,
    hours: int | None = None,
) -> tuple[ExperimentSettings, Obsession]:
    """Make a creator the only one for obsession_hours (0: until midnight): the creator of
    a (liked) video, or one picked again from the user's past obsessions. Counts the pick.

    With `hours` (picked from a video's info sheet) it lasts that long instead, and works
    with obsession mode's setting off: experimental features on is enough."""
    from app.services import feed  # here: it imports a lot

    _allowed(user)
    row = get_settings(db, user)
    now = now or utcnow()
    if hours is None and not row.obsession_enabled:
        raise ExperimentError("Obsession mode isn't on.")
    if obsession_for(db, user, row, now) is not None:
        raise LockedError("You already have an obsession.")
    if video_id is not None:
        video = feed.viewable_video(db, user, video_id)
        if video is None or video.creator_id is None:
            raise NotFoundError("Not found.")
        creator_id = video.creator_id
    elif creator_id is None or _best_video(db, user, creator_id) is None:
        raise NotFoundError("Not found.")
    row.obsession_creator_id = creator_id
    row.obsession_until = obsession_end(row, now, hours)
    row.obsession_depth = 0
    row.obsession_fetched_at = None
    row.obsession_job_id = None
    db.add(row)
    count = db.get(ObsessionCount, (user.id, creator_id))
    if count is None:
        count = ObsessionCount(user_id=user.id, creator_id=creator_id, times=0)
        db.add(count)
    count.times = (count.times or 0) + 1
    count.last_at = now
    db.add(ObsessionStart(user_id=user.id, creator_id=creator_id, started_at=now))
    db.commit()
    obsession = obsession_for(db, user, row, now)
    assert obsession is not None
    return row, obsession


def end_obsession(db: Session, user_id: int) -> bool:
    """End a user's obsession now (an admin did it, or turned their experimental features
    off). Returns whether there was one. It still counts as picked."""
    row = db.get(ExperimentSettings, user_id)
    if row is None or row.obsession_creator_id is None:
        return False
    row.obsession_creator_id = None
    row.obsession_until = None
    row.obsession_depth = 0
    row.obsession_fetched_at = None
    row.obsession_job_id = None
    db.add(row)
    db.commit()
    return True


@dataclass(frozen=True)
class PastObsession:
    creator: Creator
    times: int
    last_at: datetime
    video: Video  # their most popular video the user can see (for a thumbnail)


def _best_video(db: Session, user: User, creator_id: int) -> Video | None:
    """The creator's most popular video this user can see, or None (then they can't be
    picked: the obsession feed would be empty)."""
    from app.services import feed  # here: it imports a lot

    return db.scalar(
        feed.visible_videos(rule_for(db, user))
        .where(Video.creator_id == creator_id)
        .order_by(Video.thumb_path.is_(None), Video.popularity.desc().nulls_last(), Video.id.desc())
        .limit(1)
    )


def past_obsessions(db: Session, user: User, limit: int = 100) -> list[PastObsession]:
    """The creators this user has picked before, most picked first (then most recent).
    Only ones with a video the user can still see."""
    rows = db.execute(
        select(ObsessionCount, Creator)
        .join(Creator, Creator.id == ObsessionCount.creator_id)
        .where(ObsessionCount.user_id == user.id, ObsessionCount.times > 0)
        .order_by(ObsessionCount.times.desc(), ObsessionCount.last_at.desc())
    ).all()
    out: list[PastObsession] = []
    for count, creator in rows:
        video = _best_video(db, user, creator.id)
        if video is None:
            continue
        out.append(PastObsession(creator, count.times, count.last_at, video))
        if len(out) >= limit:
            break
    return out


def merge_creators(db: Session, target_id: int, source_ids: set[int]) -> None:
    """Creators merged into target_id: add up their obsession counts and move today's
    obsessions over. The caller commits."""
    for count in db.scalars(
        select(ObsessionCount).where(ObsessionCount.creator_id.in_(source_ids))
    ).all():
        into = db.get(ObsessionCount, (count.user_id, target_id))
        if into is None:
            db.add(
                ObsessionCount(
                    user_id=count.user_id,
                    creator_id=target_id,
                    times=count.times,
                    last_at=count.last_at,
                )
            )
        else:
            into.times += count.times
            into.last_at = max(into.last_at, count.last_at)
        db.delete(count)
    for row in db.scalars(
        select(ExperimentSettings).where(ExperimentSettings.obsession_creator_id.in_(source_ids))
    ).all():
        row.obsession_creator_id = target_id
    for start in db.scalars(
        select(ObsessionStart).where(ObsessionStart.creator_id.in_(source_ids))
    ).all():
        start.creator_id = target_id
    db.flush()


def _ordered_ids(raw: str | None) -> list[int]:
    """'1,2,3' -> [1, 2, 3], keeping the order (the last ones are the most recent)."""
    if not raw:
        return []
    return [int(p) for p in raw.split(",") if p.strip().isdigit() and len(p.strip()) <= 9][-450:]


def obsession_feed(
    db: Session,
    user: User,
    rule: Rule,
    obsession: Obsession,
    exclude: str | None,
    page: int,
) -> tuple[list[Video], int]:
    """A page of the obsession feed and how many of the creator's videos are new to the
    user. First everything the app doesn't have yet (new to the user first, then ones
    they've watched or liked; never disliked ones), most popular first. Once it has them
    all, it loops: a shuffle of the lot, leaving out the last few shown."""
    from app.services import feed  # here: it imports a lot

    disliked = select(Verdict.video_id).where(Verdict.user_id == user.id, Verdict.value == DISLIKE)
    videos = list(
        db.scalars(
            feed.visible_videos(rule)
            .where(Video.creator_id == obsession.creator.id, Video.id.not_in(disliked))
            .order_by(Video.popularity.desc().nulls_last(), Video.id.desc())
        )
    )
    ids = [v.id for v in videos]
    seen = set(
        db.scalars(select(View.video_id).where(View.user_id == user.id, View.video_id.in_(ids)))
    ) | set(
        db.scalars(
            select(Verdict.video_id).where(Verdict.user_id == user.id, Verdict.video_id.in_(ids))
        )
    )
    unseen = sum(1 for v in videos if v.id not in seen)
    shown = _ordered_ids(exclude)
    have = set(shown)
    fresh = [v for v in videos if v.id not in have]
    if fresh:
        fresh.sort(key=lambda v: v.id in seen)  # stable: new to the user first
        return fresh[:page], unseen
    return _loop(videos, shown, page), unseen


def _loop(videos: list[Video], shown: list[int], page: int) -> list[Video]:
    """A full page of shuffles of all the videos, where none comes back within LOOP_GAP
    of being shown (or fewer, when there aren't that many)."""
    if not videos:
        return []
    gap = min(LOOP_GAP, len(videos) - 1)
    recent = shown[-gap:] if gap > 0 else []
    out: list[Video] = []
    while len(out) < page:
        batch = list(videos)
        random.shuffle(batch)
        added = 0
        for video in batch:
            if gap > 0 and video.id in recent[-gap:]:
                continue
            out.append(video)
            recent.append(video.id)
            added += 1
            if len(out) >= page:
                break
        if not added:
            break
    return out


def maybe_fetch_more(
    db: Session,
    user: User,
    obsession: Obsession,
    importer: ImporterClient,
    first_limit: int,
    unseen: int,
    now: datetime | None = None,
) -> None:
    """Ask the importer for more of the creator when it's time (see FETCH_GAP)."""
    row = get_settings(db, user)
    now = now or utcnow()
    depth = row.obsession_depth or 0
    if depth:
        if row.obsession_fetched_at and now - row.obsession_fetched_at < FETCH_GAP:
            return
        if depth >= MAX_DEPTH or unseen >= FETCH_WHEN_UNSEEN:
            return
    creator = obsession.creator
    source = db.get(Source, creator.source_id)
    if source is None or not source.is_enabled:
        return
    try:
        if row.obsession_job_id is not None:
            job = importer.get_job(row.obsession_job_id)
            if job.get("status") in ("queued", "running"):
                return
        url = sources.build_watch_url(source, "creator", creator.handle or creator.name)
        next_depth = min(MAX_DEPTH, depth * 2) if depth else first_limit
        job = importer.start_import(url, next_depth, origin="obsession", requested_by=user.username)
        row.obsession_job_id = job.get("id")
        row.obsession_depth = next_depth
    except (ImporterError, sources.SourceError) as exc:
        log.warning("Obsession fetch for creator %s: %s", creator.id, exc)
        row.obsession_depth = max(depth, first_limit)
    row.obsession_fetched_at = now
    db.add(row)
    db.commit()


# --- timed mode's "Time's up" messages ---------------------------------------------------

MAX_REST_MESSAGES = 200
REST_TITLE_MAX = 60
REST_BODY_MAX = 200


class RestMessageNotFoundError(LookupError):
    pass


def rest_messages(db: Session) -> list[RestMessage]:
    """Every "Time's up" heading and message, in the admin page's order."""
    return list(db.scalars(select(RestMessage).order_by(RestMessage.sort_order, RestMessage.id)))


def _clean_rest(title: str | None, body: str | None) -> tuple[str | None, str | None]:
    out: list[str | None] = []
    for value, most, what in ((title, REST_TITLE_MAX, "heading"), (body, REST_BODY_MAX, "message")):
        if value is None:
            out.append(None)
            continue
        value = " ".join(value.split())
        if not value:
            raise ExperimentError(f"The {what} can't be empty.")
        if len(value) > most:
            raise ExperimentError(f"Keep the {what} to {most} characters.")
        out.append(value)
    return out[0], out[1]


def add_rest_message(db: Session, title: str, body: str) -> RestMessage:
    clean_title, clean_body = _clean_rest(title, body)
    if (db.scalar(select(func.count()).select_from(RestMessage)) or 0) >= MAX_REST_MESSAGES:
        raise ExperimentError(f"That's {MAX_REST_MESSAGES} already. Remove one first.")
    last = db.scalar(select(func.max(RestMessage.sort_order)))
    message = RestMessage(
        title=clean_title, body=clean_body, sort_order=(last if last is not None else -1) + 1
    )
    db.add(message)
    db.commit()
    return message


def update_rest_message(
    db: Session, message_id: int, title: str | None = None, body: str | None = None
) -> RestMessage:
    message = db.get(RestMessage, message_id)
    if message is None:
        raise RestMessageNotFoundError
    clean_title, clean_body = _clean_rest(title, body)
    if clean_title is not None:
        message.title = clean_title
    if clean_body is not None:
        message.body = clean_body
    db.commit()
    return message


def delete_rest_message(db: Session, message_id: int) -> None:
    message = db.get(RestMessage, message_id)
    if message is None:
        raise RestMessageNotFoundError
    db.delete(message)
    db.commit()
