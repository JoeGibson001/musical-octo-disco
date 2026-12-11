"""Picks: Movies and TV, and Date ideas (CLAUDE.md section 22).

Card feeds for signed-in users, likes and dislikes, and what linked accounts both like.
Date ideas belong to an area: your home area, your linked accounts' home areas, and
trips (travel mode) yours or theirs.
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any

from sqlalchemy import Select, and_, delete, func, or_, select
from sqlalchemy.orm import Session, aliased
from sqlalchemy.sql.elements import ColumnElement

from app.db import utcnow
from app.models import (
    DISLIKE,
    LIKE,
    PICK_DATE,
    PICK_GONE,
    PICK_KINDS,
    PICK_READY,
    PICK_WATCH,
    DateArea,
    DateHome,
    DateTrip,
    Pick,
    PickVerdict,
    Tag,
    User,
)
from app.services import links, visibility
from app.services.experiments import TIME_ZONE
from app.services.media import MediaError, get_or_create_tags, normalise_tags, safe_media_path
from app.services.sources import get_source_by_platform

KIND_LABELS = {PICK_WATCH: "Movies & TV", PICK_DATE: "Date ideas"}
PAGE_SIZE = 10
MAX_PAGE = 50
MAX_EXCLUDE = 2000
MAX_TRIPS = 20
MAX_TRIP_DAYS = 60
PLACE_MAX = 200

FILTER_LIKED = "liked"
FILTER_DISLIKED = "disliked"
FILTER_MATCH = "match"
FILTER_PARTNER = "partner"
FILTER_TRIP = "trip"


class PickError(ValueError):
    pass


class PickNotFoundError(LookupError):
    pass


# --- filters -----------------------------------------------------------------------------


@dataclass(frozen=True)
class PickFilter:
    name: str
    id: int | None = None

    def __str__(self) -> str:
        return self.name if self.id is None else f"{self.name}:{self.id}"


def parse_filter(raw: str | None, kind: str) -> PickFilter | None:
    """None (the main feed), liked, disliked, match:<user id>, partner:<user id>, and for
    date ideas trip:<id>."""
    if not raw:
        return None
    if raw in (FILTER_LIKED, FILTER_DISLIKED):
        return PickFilter(raw)
    name, _, value = raw.partition(":")
    allowed = (FILTER_MATCH, FILTER_PARTNER) + ((FILTER_TRIP,) if kind == PICK_DATE else ())
    if name not in allowed or not value.isdigit() or int(value) <= 0:
        raise PickError(f"Unknown filter {raw!r}.")
    return PickFilter(name, int(value))


def parse_exclude(raw: str | None) -> set[int]:
    if not raw:
        return set()
    ids: set[int] = set()
    for part in raw.split(","):
        part = part.strip()
        if part.isdigit():
            ids.add(int(part))
        if len(ids) >= MAX_EXCLUDE:
            break
    return ids


def check_kind(kind: str) -> str:
    if kind not in PICK_KINDS:
        raise PickNotFoundError
    return kind


# --- queries -----------------------------------------------------------------------------


def today() -> date:
    return utcnow().astimezone(TIME_ZONE).date()


def not_over(on: date | None = None) -> ColumnElement[bool]:
    """Ideas for an event that's already over drop out."""
    day = (on or today()).isoformat()
    return or_(Pick.ends_on.is_(None), Pick.ends_on >= day)


def visible_picks(rule: visibility.Rule, kind: str) -> Select[tuple[Pick]]:
    return select(Pick).where(
        Pick.kind == kind,
        Pick.status == PICK_READY,
        rule.clause(Pick.source_id),
        ~Pick.tags.any(Tag.is_hidden.is_(True)),
    )


def judged_ids(user_id: int) -> Select[tuple[int]]:
    return select(PickVerdict.pick_id).where(PickVerdict.user_id == user_id)


def liked_by(user_id: int) -> Select[tuple[int]]:
    return select(PickVerdict.pick_id).where(
        PickVerdict.user_id == user_id, PickVerdict.value == LIKE
    )


def viewable_pick(db: Session, user: User | None, pick_id: int) -> Pick | None:
    """The pick if this viewer may open it (card, poster). Admins: any on their sources."""
    if user is None:
        return None
    pick = db.get(Pick, pick_id)
    if pick is None:
        return None
    rule = visibility.rule_for(db, user)
    if user.is_admin:
        return pick if user.is_super_admin or rule.allows(pick.source_id) else None
    if pick.status != PICK_READY or not rule.allows(pick.source_id):
        return None
    return pick


# --- date areas, homes and trips -----------------------------------------------------------


def area_key(place: str) -> str:
    return " ".join(place.lower().replace(",", ", ").split())[:PLACE_MAX]


def clean_place(place: str) -> str:
    clean = " ".join(place.split())
    if len(clean) < 2:
        raise PickError("Enter a suburb, town or city.")
    if len(clean) > PLACE_MAX:
        raise PickError(f"Keep the place to {PLACE_MAX} characters.")
    return clean


def get_or_create_area(db: Session, place: str) -> DateArea:
    label = clean_place(place)
    key = area_key(label)
    area = db.scalar(select(DateArea).where(DateArea.key == key))
    if area is None:
        area = DateArea(key=key, label=label)
        db.add(area)
        db.flush()
    elif area.label == area.key and label != key:
        area.label = label  # made by the importer in lower case; a person's spelling wins
    return area


def home_of(db: Session, user_id: int) -> DateHome | None:
    return db.get(DateHome, user_id)


def set_home(db: Session, user: User, place: str) -> DateHome:
    area = get_or_create_area(db, place)
    home = db.get(DateHome, user.id)
    if home is None:
        home = DateHome(user_id=user.id, area_id=area.id)
        db.add(home)
    else:
        home.area_id = area.id
        home.set_at = utcnow()
    db.commit()
    db.refresh(home)
    return home


def clear_home(db: Session, user: User) -> None:
    db.execute(delete(DateHome).where(DateHome.user_id == user.id))
    db.commit()


def _people(db: Session, user: User) -> list[int]:
    """You and your linked accounts: whose homes and trips your date ideas come from."""
    return [user.id, *links.partner_ids(db, user.id)]


def home_area_ids(db: Session, user: User) -> list[int]:
    return list(db.scalars(select(DateHome.area_id).where(DateHome.user_id.in_(_people(db, user)))))


def trips_for(db: Session, user: User, *, include_past: bool = False) -> list[DateTrip]:
    """Your trips and your linked accounts' trips, soonest first."""
    query = select(DateTrip).where(DateTrip.user_id.in_(_people(db, user)))
    if not include_past:
        query = query.where(DateTrip.ends_on >= today().isoformat())
    return list(db.scalars(query.order_by(DateTrip.starts_on, DateTrip.id)))


def get_trip(db: Session, user: User, trip_id: int) -> DateTrip:
    trip = db.get(DateTrip, trip_id)
    if trip is None or trip.user_id not in _people(db, user):
        raise PickNotFoundError
    return trip


def _parse_day(raw: str, what: str) -> date:
    try:
        return date.fromisoformat(raw)
    except ValueError:
        raise PickError(f"Pick a {what} date.") from None


def add_trip(db: Session, user: User, place: str, starts_on: str, ends_on: str) -> DateTrip:
    start = _parse_day(starts_on, "start")
    end = _parse_day(ends_on, "end")
    if end < start:
        raise PickError("The trip can't end before it starts.")
    if end < today():
        raise PickError("That trip is already over.")
    if (end - start).days + 1 > MAX_TRIP_DAYS:
        raise PickError(f"Keep a trip to {MAX_TRIP_DAYS} days.")
    mine = db.scalar(
        select(func.count())
        .select_from(DateTrip)
        .where(DateTrip.user_id == user.id, DateTrip.ends_on >= today().isoformat())
    )
    if (mine or 0) >= MAX_TRIPS:
        raise PickError(f"That's {MAX_TRIPS} trips coming up already.")
    area = get_or_create_area(db, place)
    trip = DateTrip(
        user_id=user.id, area_id=area.id, starts_on=start.isoformat(), ends_on=end.isoformat()
    )
    db.add(trip)
    db.commit()
    db.refresh(trip)
    return trip


def delete_trip(db: Session, user: User, trip_id: int) -> None:
    trip = db.get(DateTrip, trip_id)
    if trip is None or trip.user_id != user.id:
        raise PickNotFoundError
    db.delete(trip)
    db.commit()


def trip_clause(trip: DateTrip) -> ColumnElement[bool]:
    """Ideas for the trip's place, minus events that aren't on while you're there."""
    return and_(
        Pick.area_id == trip.area_id,
        or_(
            Pick.starts_on.is_(None),
            and_(
                Pick.starts_on <= trip.ends_on,
                or_(Pick.ends_on.is_(None), Pick.ends_on >= trip.starts_on),
            ),
        ),
    )


# --- feed --------------------------------------------------------------------------------


@dataclass
class FeedPage:
    items: list[Pick]
    more: bool
    title: str | None = None


def feed(
    db: Session,
    user: User,
    kind: str,
    flt: PickFilter | None,
    *,
    exclude: set[int] | None = None,
    limit: int = PAGE_SIZE,
) -> FeedPage:
    """A page of picks. Every feed pages by exclusion: pass the ids you already have."""
    limit = max(1, min(limit, MAX_PAGE))
    rule = visibility.rule_for(db, user)
    query = visible_picks(rule, kind)
    if exclude:
        query = query.where(Pick.id.not_in(exclude))
    title: str | None = None
    order: list[Any] = [Pick.popularity.desc().nulls_last(), Pick.id.desc()]

    if flt is None:
        query = query.where(Pick.id.not_in(judged_ids(user.id)))
        if kind == PICK_DATE:
            query = query.where(Pick.area_id.in_(home_area_ids(db, user) or [-1]), not_over())
    elif flt.name in (FILTER_LIKED, FILTER_DISLIKED):
        mine = aliased(PickVerdict)
        value = LIKE if flt.name == FILTER_LIKED else DISLIKE
        query = query.join(mine, and_(mine.pick_id == Pick.id, mine.user_id == user.id)).where(
            mine.value == value
        )
        order = [mine.updated_at.desc(), Pick.id.desc()]
        title = "Liked" if value == LIKE else "Disliked"
    elif flt.name in (FILTER_MATCH, FILTER_PARTNER):
        try:
            _, partner = links.get_partner(db, user.id, flt.id or 0)
        except links.LinkNotFoundError:
            raise PickNotFoundError from None
        theirs = aliased(PickVerdict)
        query = query.join(
            theirs, and_(theirs.pick_id == Pick.id, theirs.user_id == partner.id)
        ).where(theirs.value == LIKE)
        if flt.name == FILTER_MATCH:
            query = query.where(Pick.id.in_(liked_by(user.id)))
            title = f"You and {partner.username}"
        else:
            query = query.where(Pick.id.not_in(judged_ids(user.id)))
            title = f"{partner.username} likes"
        order = [theirs.updated_at.desc(), Pick.id.desc()]
    elif flt.name == FILTER_TRIP:
        trip = get_trip(db, user, flt.id or 0)
        query = query.where(trip_clause(trip), Pick.id.not_in(judged_ids(user.id)))
        title = trip.area.label
    rows = list(db.scalars(query.order_by(*order).limit(limit + 1)))
    return FeedPage(rows[:limit], len(rows) > limit, title)


def remaining(db: Session, user: User, kind: str, trip: DateTrip | None = None) -> int:
    """How many unjudged picks the main feed (or a trip's) still has for this user."""
    query = visible_picks(visibility.rule_for(db, user), kind).where(
        Pick.id.not_in(judged_ids(user.id))
    )
    if trip is not None:
        query = query.where(trip_clause(trip))
    elif kind == PICK_DATE:
        query = query.where(Pick.area_id.in_(home_area_ids(db, user) or [-1]), not_over())
    return db.scalar(query.with_only_columns(func.count(Pick.id))) or 0


def verdicts_for(db: Session, user_id: int, ids: list[int]) -> dict[int, str]:
    if not ids:
        return {}
    return dict(
        db.execute(
            select(PickVerdict.pick_id, PickVerdict.value).where(
                PickVerdict.user_id == user_id, PickVerdict.pick_id.in_(ids)
            )
        )
        .tuples()
        .all()
    )


# --- verdicts and matches ------------------------------------------------------------------


def matches_for(db: Session, user_id: int, pick_id: int) -> list[User]:
    """Linked users who also like this pick (checked right after you like it)."""
    ids = links.partner_ids(db, user_id)
    if not ids:
        return []
    likers = db.scalars(
        select(PickVerdict.user_id).where(
            PickVerdict.pick_id == pick_id,
            PickVerdict.value == LIKE,
            PickVerdict.user_id.in_(ids),
        )
    )
    users = [db.get(User, uid) for uid in likers]
    return sorted((u for u in users if u is not None and u.is_active), key=lambda u: u.username)


def set_verdict(db: Session, user: User, pick: Pick, value: str) -> list[User]:
    """Like or dislike. Returns the linked accounts that like it too (a match)."""
    if value not in (LIKE, DISLIKE):
        raise PickError("A verdict is like or dislike.")
    row = db.get(PickVerdict, (user.id, pick.id))
    if row is None:
        db.add(PickVerdict(user_id=user.id, pick_id=pick.id, value=value))
    elif row.value != value:
        row.value = value
        row.updated_at = utcnow()
    db.commit()
    return matches_for(db, user.id, pick.id) if value == LIKE else []


def clear_verdict(db: Session, user: User, pick: Pick) -> None:
    db.execute(
        delete(PickVerdict).where(PickVerdict.user_id == user.id, PickVerdict.pick_id == pick.id)
    )
    db.commit()


@dataclass
class LinkCounts:
    kind: str
    both_like: int
    to_try: int  # they like it and you haven't judged it yet


def link_counts(db: Session, user: User, partner_id: int) -> list[LinkCounts]:
    """For the Matches screen: what you and a linked account both like, per category."""
    rule = visibility.rule_for(db, user)
    out = []
    for kind in PICK_KINDS:
        ids = visible_picks(rule, kind).with_only_columns(Pick.id)

        def count(*where: ColumnElement[bool], ids: Any = ids) -> int:
            query = select(func.count()).select_from(Pick).where(Pick.id.in_(ids), *where)
            return db.scalar(query) or 0

        theirs = Pick.id.in_(liked_by(partner_id))
        out.append(
            LinkCounts(
                kind=kind,
                both_like=count(theirs, Pick.id.in_(liked_by(user.id))),
                to_try=count(theirs, Pick.id.not_in(judged_ids(user.id))),
            )
        )
    return out


# --- registration (the importer) -------------------------------------------------------------


def _popularity(kind: str, rating: float | None, info: dict[str, Any]) -> float:
    """0 to 1. Movies and TV: the community rating, with a lean to recently added ones.
    Date ideas: how good Claude thought the idea is (appeal, 1 to 10)."""
    if kind == PICK_DATE:
        appeal = info.get("appeal")
        try:
            return max(0.0, min(1.0, float(appeal) / 10))
        except (TypeError, ValueError):
            return 0.5
    base = 0.5 if rating is None else max(0.0, min(1.0, rating / 10))
    added = info.get("date_added")
    bonus = 0.0
    if isinstance(added, str):
        try:
            when = datetime.fromisoformat(added.replace("Z", "+00:00"))
            days = max(0.0, (utcnow() - when).total_seconds() / 86400)
            bonus = 0.15 * math.exp(-days / 60)
        except ValueError:
            pass
    return round(0.85 * base + bonus, 6)


def register_pick(db: Session, data: Any) -> tuple[Pick, bool]:
    """Add or update a pick (idempotent on platform + external_id)."""
    source = get_source_by_platform(db, data.platform)
    if source is None:
        raise MediaError(f"No source for platform {data.platform!r}.")
    if source.kind != data.kind:
        raise MediaError(f"{source.name} isn't a {KIND_LABELS[data.kind]} source.")
    pick = db.scalar(
        select(Pick).where(Pick.platform == data.platform, Pick.external_id == data.external_id)
    )
    created = pick is None
    if pick is None:
        pick = Pick(platform=data.platform, external_id=data.external_id, kind=data.kind)
        db.add(pick)
    pick.source_id = source.id
    pick.title = data.title[:512]
    pick.subtitle = (data.subtitle or "")[:255]
    pick.description = data.description or ""
    pick.url = data.url or ""
    pick.thumb_path = safe_media_path(data.thumb_path)
    pick.metadata_path = safe_media_path(data.metadata_path)
    info = dict(data.info or {})
    pick.info = json.dumps(info, ensure_ascii=False)
    pick.rating = data.rating
    pick.starts_on = data.starts_on
    pick.ends_on = data.ends_on
    if data.area_key:
        area = db.scalar(select(DateArea).where(DateArea.key == area_key(data.area_key)))
        if area is None:
            area = get_or_create_area(db, data.area_key)
        pick.area_id = area.id
    if pick.status == PICK_GONE:
        pick.status = PICK_READY
    pick.popularity = _popularity(data.kind, data.rating, info)
    pick.tags = get_or_create_tags(db, normalise_tags(data.tags))
    db.commit()
    return pick, created


def mark_present(db: Session, platform: str, external_ids: list[str]) -> tuple[int, int]:
    """A full sync's list of what's on the server: anything else goes (status gone), and
    anything back comes back. Returns (gone, back)."""
    present = set(external_ids)
    gone = back = 0
    for pick in db.scalars(select(Pick).where(Pick.platform == platform)):
        if pick.external_id in present and pick.status == PICK_GONE:
            pick.status = PICK_READY
            back += 1
        elif pick.external_id not in present and pick.status == PICK_READY:
            pick.status = PICK_GONE
            gone += 1
    db.commit()
    return gone, back


def info_of(pick: Pick) -> dict[str, Any]:
    try:
        value = json.loads(pick.info or "{}")
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


def known_titles(db: Session, area_id: int, limit: int = 300) -> list[str]:
    """Ideas an area already has, so research doesn't repeat them."""
    return list(
        db.scalars(
            select(Pick.title)
            .where(Pick.area_id == area_id)
            .order_by(Pick.imported_at.desc())
            .limit(limit)
        )
    )


def trip_days(trip: DateTrip) -> int:
    return (date.fromisoformat(trip.ends_on) - date.fromisoformat(trip.starts_on)).days + 1


def soon(days: int = 0) -> str:
    return (today() + timedelta(days=days)).isoformat()
