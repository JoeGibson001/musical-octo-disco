"""Experimental features: /api/v1/experiments (CLAUDE.md section 19).

Only for accounts an admin turned experimental features on for. The settings are the
user's own; timed mode locks itself while a timer or its cooldown runs.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status

from app.db import utcnow
from app.deps import DbDep, UserDep, csrf_protect
from app.models import ExperimentSettings, User
from app.schemas.experiments import ExperimentsIn, ExperimentsOut, TimerIn
from app.services import experiments

router = APIRouter(
    prefix="/api/v1/experiments", tags=["experiments"], dependencies=[Depends(csrf_protect)]
)


def _out(user: User, row: ExperimentSettings) -> ExperimentsOut:
    now = utcnow()
    state = experiments.timer_state(user, row, now)
    return ExperimentsOut(
        timed_enabled=row.timed_enabled,
        timer_max_minutes=row.timer_max_minutes,
        cooldown_minutes=row.cooldown_minutes,
        shrink_enabled=row.shrink_enabled,
        shrink_rate=row.shrink_rate,
        shrink_restore_minutes=row.shrink_restore_minutes,
        state=state.state,  # type: ignore[arg-type]
        until=state.until,
        locked=state.locked,
        now=now,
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
    return _out(user, experiments.get_settings(db, user))


@router.put("", response_model=ExperimentsOut)
def put_experiments(body: ExperimentsIn, user: UserDep, db: DbDep) -> ExperimentsOut:
    try:
        row = experiments.update(db, user, **body.model_dump())
    except experiments.ExperimentError as exc:
        raise _error(exc) from None
    return _out(user, row)


@router.post("/timer", response_model=ExperimentsOut)
def start_timer(body: TimerIn, user: UserDep, db: DbDep) -> ExperimentsOut:
    """Start a timer: content loads until it ends, then the cooldown starts."""
    try:
        row = experiments.start_timer(db, user, body.minutes)
    except experiments.ExperimentError as exc:
        raise _error(exc) from None
    return _out(user, row)
