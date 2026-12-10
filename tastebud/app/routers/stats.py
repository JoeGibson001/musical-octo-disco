"""The Stats screen: your week, month, year or all time (CLAUDE.md section 21)."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query, status

from app.deps import DbDep, UserDep
from app.schemas.stats import StatsOut
from app.services import stats

router = APIRouter(prefix="/api/v1", tags=["stats"])


@router.get("/stats", response_model=StatsOut)
def get_stats(
    user: UserDep,
    db: DbDep,
    period: str = "week",
    offset: int = Query(default=0, ge=0, le=stats.MAX_OFFSET),
) -> StatsOut:
    """period = week, month, year or all; offset = how many periods back (0 = this one).
    Counts are your own; creators and tags you can't see are left out of the lists."""
    try:
        return StatsOut.model_validate(stats.build(db, user, period, offset))
    except stats.StatsError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from None
