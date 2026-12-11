"""What date idea research costs, and the monthly cap on it (CLAUDE.md section 22).

Each research job stores its cost (`jobs.cost_usd`), worked out from the token and web
search counts Claude reports. Before a run starts, this month's spend (Sydney months)
plus what a run usually costs must stay within the cap, so the cap is never passed by
more than one unusually long run.
"""

from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db import utcnow
from app.models import ORIGIN_RESEARCH, Job

# US$ per million tokens: input, output, cache write (5 minutes), cache read.
PRICES: dict[str, tuple[float, float, float, float]] = {
    "claude-opus-5-5": (4.0, 20.0, 5.0, 0.20),
    "claude-opus-5": (5.0, 25.0, 6.25, 0.50),
    "claude-sonnet-5-5": (2.0, 10.0, 2.50, 0.10),
    "claude-sonnet-5": (2.0, 10.0, 2.50, 0.20),
    "claude-haiku-5-5": (0.10, 0.50, 0.125, 0.01),
    "claude-fable-5-2": (8.0, 40.0, 10.0, 0.20),
}
# A model not listed is costed like the dearest one, so the cap errs on the safe side.
UNKNOWN = max(PRICES.values())
WEB_SEARCH = 0.01  # US$10 per 1000 searches; web fetch costs only its tokens
# What a run is assumed to cost before this month has any to go by.
TYPICAL_RUN = 1.25
TIME_ZONE = ZoneInfo("Australia/Sydney")


class BudgetError(RuntimeError):
    pass


def cost_of(
    model: str,
    *,
    input_tokens: int = 0,
    output_tokens: int = 0,
    cache_write: int = 0,
    cache_read: int = 0,
    searches: int = 0,
) -> float:
    price_in, price_out, price_write, price_read = PRICES.get(model, UNKNOWN)
    tokens = (
        input_tokens * price_in
        + output_tokens * price_out
        + cache_write * price_write
        + cache_read * price_read
    )
    return round(tokens / 1_000_000 + searches * WEB_SEARCH, 4)


def month_start(now: datetime | None = None) -> datetime:
    local = (now or utcnow()).astimezone(TIME_ZONE)
    return local.replace(day=1, hour=0, minute=0, second=0, microsecond=0)


def next_month(now: datetime | None = None) -> datetime:
    start = month_start(now)
    return (
        start.replace(year=start.year + 1, month=1)
        if start.month == 12
        else start.replace(month=start.month + 1)
    )


def _this_month(now: datetime | None):
    return (Job.origin == ORIGIN_RESEARCH) & (Job.created_at >= month_start(now))


def month_spend(db: Session, now: datetime | None = None) -> float:
    total = db.scalar(select(func.sum(Job.cost_usd)).where(_this_month(now)))
    return round(float(total or 0), 2)


def typical_run(db: Session, now: datetime | None = None) -> float:
    """This month's average run (at least TYPICAL_RUN), what the next one is assumed to cost."""
    average = db.scalar(select(func.avg(Job.cost_usd)).where(_this_month(now), Job.cost_usd > 0))
    return max(TYPICAL_RUN, round(float(average or 0), 2))


def check(db: Session, cap: float, now: datetime | None = None) -> None:
    """Raise BudgetError if another run could take this month past the cap."""
    spent = month_spend(db, now)
    if cap <= 0:
        raise BudgetError("Date idea research is switched off (monthly budget US$0).")
    if spent + typical_run(db, now) > cap:
        resets = next_month(now)
        raise BudgetError(
            f"This month's Claude budget is used: US${spent:.2f} of US${cap:g} spent. "
            f"It starts again on {resets.day} {resets:%b %Y}."
        )
