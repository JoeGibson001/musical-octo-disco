"""Experimental features: /api/v1/experiments (CLAUDE.md section 19).

Only for accounts an admin turned experimental features on for. The settings are the
user's own; timed mode locks itself while a timer or its cooldown runs.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status

from app.db import utcnow
from app.deps import DbDep, ImporterDep, SettingsDep, UserDep, csrf_protect
from app.models import ExperimentSettings, Mood, User
from app.schemas.experiments import (
    CookIn,
    CookOut,
    ExperimentsIn,
    ExperimentsOut,
    ObsessionIn,
    PastObsessionOut,
    RestMessageOut,
    TimerIn,
)
from app.schemas.feed import obsession_out
from app.services import experiments

router = APIRouter(
    prefix="/api/v1/experiments", tags=["experiments"], dependencies=[Depends(csrf_protect)]
)


def _out(db: DbDep, user: User, row: ExperimentSettings) -> ExperimentsOut:
    now = utcnow()
    state = experiments.timer_state(user, row, now)
    today = experiments.allowance_for(db, user, row, now)
    obsession = experiments.obsession_for(db, user, row, now)
    deeper = experiments.deeper_for(db, user, row, now)
    mood = db.get(Mood, row.deeper_mood_id) if row.deeper_mood_id is not None else None
    return ExperimentsOut(
        **{name: getattr(row, name) for name in experiments.SETTINGS},
        deeper_mood_id=mood.id if mood is not None and mood.user_id == user.id else None,
        deeper_mood_name=mood.name if mood is not None and mood.user_id == user.id else None,
        deeper_share=deeper.share if deeper else 0.0,
        state=state.state,  # type: ignore[arg-type]
        until=state.until,
        locked=state.locked,
        allowance_used=today.used if today else None,
        allowance_resets_at=today.resets_at if today else None,
        allowance_locked=bool(today and today.used_up),
        obsession=obsession_out(obsession.creator, obsession.until) if obsession else None,
        now=now,
        rest_messages=[RestMessageOut.model_validate(m) for m in experiments.rest_messages(db)]
        if row.timed_enabled
        else [],
    )


def _error(exc: experiments.ExperimentError) -> HTTPException:
    if isinstance(exc, experiments.NotAllowedError):
        return HTTPException(status.HTTP_403_FORBIDDEN, str(exc))
    if isinstance(exc, experiments.LockedError):
        return HTTPException(status.HTTP_409_CONFLICT, str(exc))
    return HTTPException(status.HTTP_400_BAD_REQUEST, str(exc))


def _allowed(user: User) -> None:
    if not user.experimental:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN, "Experimental features aren't on for your account."
        )


@router.get("", response_model=ExperimentsOut)
def get_experiments(user: UserDep, db: DbDep) -> ExperimentsOut:
    _allowed(user)
    return _out(db, user, experiments.get_settings(db, user))


@router.put("", response_model=ExperimentsOut)
def put_experiments(body: ExperimentsIn, user: UserDep, db: DbDep) -> ExperimentsOut:
    try:
        row = experiments.update(db, user, **body.model_dump())
    except experiments.ExperimentError as exc:
        raise _error(exc) from None
    return _out(db, user, row)


@router.post("/timer", response_model=ExperimentsOut)
def start_timer(body: TimerIn, user: UserDep, db: DbDep) -> ExperimentsOut:
    """Start a timer: content loads until it ends, then the cooldown starts."""
    try:
        row = experiments.start_timer(db, user, body.minutes)
    except experiments.ExperimentError as exc:
        raise _error(exc) from None
    return _out(db, user, row)


@router.post("/cook", response_model=CookOut)
def add_to_cook(body: CookIn, user: UserDep, db: DbDep) -> CookOut:
    """Cook one: put the picked video or recipe in the "To cook" collection."""
    try:
        collection = experiments.add_to_cook(db, user, body.kind, body.id)
    except experiments.NotFoundError:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not found.") from None
    except experiments.ExperimentError as exc:
        raise _error(exc) from None
    return CookOut(collection_id=collection.id, name=collection.name)


@router.post("/obsession", response_model=ExperimentsOut)
def start_obsession(
    body: ObsessionIn,
    user: UserDep,
    db: DbDep,
    settings: SettingsDep,
    importer: ImporterDep,
) -> ExperimentsOut:
    """Obsession mode: the picked video's creator is the only one until it ends
    (obsession_hours, or midnight). Starts fetching more of them straight away."""
    try:
        row, obsession = experiments.start_obsession(
            db, user, video_id=body.video_id, creator_id=body.creator_id, hours=body.hours
        )
    except experiments.NotFoundError:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not found.") from None
    except experiments.ExperimentError as exc:
        raise _error(exc) from None
    experiments.maybe_fetch_more(db, user, obsession, importer, settings.request_import_limit, 0)
    return _out(db, user, row)


@router.get("/obsessions", response_model=list[PastObsessionOut])
def past_obsessions(
    user: UserDep, db: DbDep, limit: Annotated[int, Query(ge=1, le=200)] = 100
) -> list[PastObsessionOut]:
    """The creators this user picked in obsession mode before, most picked first. Open
    even when experimental features are off again (the Taste screen lists them)."""
    return [
        PastObsessionOut(
            creator_id=p.creator.id,
            name=f"@{p.creator.handle}" if p.creator.handle else p.creator.name,
            avatar_url=f"/media/avatars/{p.creator.id}",
            thumb_url=f"/media/thumbs/{p.video.id}" if p.video.thumb_path else None,
            times=p.times,
            last_at=p.last_at,
        )
        for p in experiments.past_obsessions(db, user, limit)
    ]
