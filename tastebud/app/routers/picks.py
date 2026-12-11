"""Picks API: Movies and TV, Date ideas (CLAUDE.md section 22). Signed-in users only."""

from __future__ import annotations

from datetime import timedelta

from fastapi import APIRouter, Depends, HTTPException, Response, status

from app.db import utcnow
from app.deps import ContentGate, DbDep, ImporterDep, NotObsessed, UserDep, csrf_protect
from app.models import PICK_DATE, DateTrip, User
from app.schemas.feed import VerdictIn
from app.schemas.picks import (
    DateSetupOut,
    HomeIn,
    LinkPicksOut,
    PickFeedOut,
    PickOut,
    TripIn,
    TripOut,
    VerdictOut,
)
from app.schemas.recipes import LinkedUserRef
from app.services import date_ideas, links, picks
from app.services.importer_client import ImporterClient

router = APIRouter(prefix="/api/v1/picks", tags=["picks"], dependencies=[Depends(csrf_protect)])
GATES = [ContentGate, NotObsessed]


def _not_found() -> HTTPException:
    return HTTPException(status.HTTP_404_NOT_FOUND, "Not found.")


def _bad(exc: Exception) -> HTTPException:
    return HTTPException(status.HTTP_400_BAD_REQUEST, str(exc))


def _names(db: DbDep, user: User) -> dict[int, str]:
    return {partner.id: partner.username for _, partner in links.linked(db, user.id)}


def _setup(db: DbDep, user: User) -> DateSetupOut:
    home = picks.home_of(db, user.id)
    names = _names(db, user)
    partner_homes = []
    for partner_id in names:
        theirs = picks.home_of(db, partner_id)
        if theirs is not None and (home is None or theirs.area_id != home.area_id):
            partner_homes.append(theirs.area.label)
    trips = [TripOut.build(t, user.id, names) for t in picks.trips_for(db, user)]
    researching = False
    if home is not None and home.area.last_requested_at is not None:
        researching = utcnow() - home.area.last_requested_at < date_ideas.MIN_GAP
    return DateSetupOut(
        home=home.area.label if home else None,
        partner_homes=sorted(set(partner_homes)),
        trips=trips,
        researching=researching and date_ideas.available(db),
    )


@router.get("/{kind}/feed", response_model=PickFeedOut, dependencies=GATES)
def get_feed(
    kind: str,
    user: UserDep,
    db: DbDep,
    importer: ImporterDep,
    filter: str | None = None,
    exclude: str | None = None,
    limit: int = picks.PAGE_SIZE,
) -> PickFeedOut:
    """A page of picks you haven't judged (or a filter: liked, disliked, match:<user id>,
    partner:<user id>, trip:<id>). Pass the ids you already have as exclude."""
    try:
        picks.check_kind(kind)
        flt = picks.parse_filter(filter, kind)
        page = picks.feed(db, user, kind, flt, exclude=picks.parse_exclude(exclude), limit=limit)
    except picks.PickNotFoundError:
        raise _not_found() from None
    except picks.PickError as exc:
        raise _bad(exc) from None
    mine = picks.verdicts_for(db, user.id, [p.id for p in page.items])
    out = PickFeedOut(
        kind=kind,  # type: ignore[arg-type]
        items=[PickOut.build(p, mine.get(p.id)) for p in page.items],
        more=page.more,
        title=page.title,
    )
    if kind == PICK_DATE:
        trip = None
        if flt is not None and flt.name == picks.FILTER_TRIP:
            trip = picks.get_trip(db, user, flt.id or 0)
        if flt is None or trip is not None:
            _more(db, importer, user, trip)
        setup = _setup(db, user)
        out.home, out.partner_homes, out.trips = setup.home, setup.partner_homes, setup.trips
        out.researching = setup.researching or _trip_researching(trip)
    return out


def _more(db: DbDep, importer: ImporterClient, user: User, trip: DateTrip | None) -> None:
    try:
        date_ideas.maybe_more(db, importer, user, trip)
    except Exception:  # never let a research request break the feed
        db.rollback()


def _trip_researching(trip: DateTrip | None) -> bool:
    if trip is None or trip.last_requested_at is None:
        return False
    return utcnow() - trip.last_requested_at < timedelta(minutes=30)


@router.get("/item/{pick_id}", response_model=PickOut, dependencies=GATES)
def get_pick(pick_id: int, user: UserDep, db: DbDep) -> PickOut:
    pick = picks.viewable_pick(db, user, pick_id)
    if pick is None:
        raise _not_found()
    return PickOut.build(pick, picks.verdicts_for(db, user.id, [pick.id]).get(pick.id))


@router.put("/item/{pick_id}/verdict", response_model=VerdictOut, dependencies=GATES)
def set_verdict(pick_id: int, body: VerdictIn, user: UserDep, db: DbDep) -> VerdictOut:
    pick = picks.viewable_pick(db, user, pick_id)
    if pick is None:
        raise _not_found()
    matches = picks.set_verdict(db, user, pick, body.value)
    return VerdictOut(
        id=pick.id,
        verdict=body.value,
        matches=[LinkedUserRef(id=u.id, username=u.username) for u in matches],
    )


@router.delete("/item/{pick_id}/verdict", response_model=VerdictOut, dependencies=GATES)
def clear_verdict(pick_id: int, user: UserDep, db: DbDep) -> VerdictOut:
    pick = picks.viewable_pick(db, user, pick_id)
    if pick is None:
        raise _not_found()
    picks.clear_verdict(db, user, pick)
    return VerdictOut(id=pick.id, verdict=None)


# --- date ideas: home area and trips ---------------------------------------------------------


@router.get("/dates/setup", response_model=DateSetupOut)
def get_setup(user: UserDep, db: DbDep) -> DateSetupOut:
    return _setup(db, user)


@router.put("/dates/home", response_model=DateSetupOut)
def set_home(body: HomeIn, user: UserDep, db: DbDep, importer: ImporterDep) -> DateSetupOut:
    """Your area for date ideas (suburb, town or city). A new area gets researched."""
    try:
        picks.set_home(db, user, body.place)
    except picks.PickError as exc:
        raise _bad(exc) from None
    try:
        date_ideas.for_new_home(db, importer, user)
    except Exception:
        db.rollback()
    return _setup(db, user)


@router.delete("/dates/home", response_model=DateSetupOut)
def clear_home(user: UserDep, db: DbDep) -> DateSetupOut:
    picks.clear_home(db, user)
    return _setup(db, user)


@router.post("/dates/trips", response_model=DateSetupOut, status_code=201)
def add_trip(body: TripIn, user: UserDep, db: DbDep, importer: ImporterDep) -> DateSetupOut:
    """Travel mode: where you'll be and when. It gets researched straight away."""
    try:
        trip = picks.add_trip(db, user, body.place, body.starts_on, body.ends_on)
    except picks.PickError as exc:
        raise _bad(exc) from None
    try:
        date_ideas.for_new_trip(db, importer, user, trip)
    except Exception:
        db.rollback()
    return _setup(db, user)


@router.delete("/dates/trips/{trip_id}", status_code=204)
def delete_trip(trip_id: int, user: UserDep, db: DbDep) -> Response:
    try:
        picks.delete_trip(db, user, trip_id)
    except picks.PickNotFoundError:
        raise _not_found() from None
    return Response(status_code=204)


# --- linked accounts -------------------------------------------------------------------------


@router.get("/links/{partner_id}", response_model=list[LinkPicksOut])
def link_counts(partner_id: int, user: UserDep, db: DbDep) -> list[LinkPicksOut]:
    """What you and a linked account both like, per category."""
    try:
        links.get_partner(db, user.id, partner_id)
    except links.LinkNotFoundError:
        raise _not_found() from None
    return [
        LinkPicksOut(
            kind=c.kind,  # type: ignore[arg-type]
            label=picks.KIND_LABELS[c.kind],
            both_like=c.both_like,
            to_try=c.to_try,
        )
        for c in picks.link_counts(db, user, partner_id)
    ]
