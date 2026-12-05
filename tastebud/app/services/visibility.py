"""Source visibility per viewer (CLAUDE.md section 8).

Each subject (guests, or one user) has a mode:
  all         every source, including ones added later
  all_except  every source except the listed ones (new sources visible)
  only        only the listed sources (new sources hidden until added)

No row means the default: `all` for users, `only` with no sources for guests.
Admin screens ignore visibility; the player always applies the viewer's own rule.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field

from sqlalchemy import ColumnElement, false, select, true
from sqlalchemy.orm import Session

from app.models import (
    MODE_ALL,
    MODE_ALL_EXCEPT,
    MODE_ONLY,
    MODES,
    SUBJECT_GUEST,
    Source,
    User,
    Visibility,
    VisibilitySource,
)


class VisibilityError(ValueError):
    pass


@dataclass(frozen=True)
class Rule:
    mode: str
    source_ids: frozenset[int] = field(default_factory=frozenset)

    def allows(self, source_id: int) -> bool:
        if self.mode == MODE_ALL:
            return True
        if self.mode == MODE_ALL_EXCEPT:
            return source_id not in self.source_ids
        return source_id in self.source_ids

    def clause(self, column: ColumnElement[int]) -> ColumnElement[bool]:
        """A WHERE condition on a source_id column."""
        if self.mode == MODE_ALL:
            return true()
        if self.mode == MODE_ALL_EXCEPT:
            return column.not_in(self.source_ids) if self.source_ids else true()
        return column.in_(self.source_ids) if self.source_ids else false()


DEFAULT_USER_RULE = Rule(MODE_ALL)
DEFAULT_GUEST_RULE = Rule(MODE_ONLY)


def subject_for(user: User | None) -> str:
    return SUBJECT_GUEST if user is None else f"user:{user.id}"


def _row(db: Session, user: User | None) -> Visibility | None:
    return db.scalar(select(Visibility).where(Visibility.subject == subject_for(user)))


def _rule_from_row(row: Visibility) -> Rule:
    return Rule(row.mode, frozenset(s.source_id for s in row.sources))


def rule_for(db: Session, user: User | None) -> Rule:
    row = _row(db, user)
    if row is not None:
        return _rule_from_row(row)
    return DEFAULT_GUEST_RULE if user is None else DEFAULT_USER_RULE


def set_rule(db: Session, user: User | None, mode: str, source_ids: Iterable[int]) -> Rule:
    if mode not in MODES:
        raise VisibilityError(f"Unknown mode {mode!r}.")
    wanted = set(source_ids)
    if wanted:
        known = set(db.scalars(select(Source.id).where(Source.id.in_(wanted))))
        if unknown := wanted - known:
            raise VisibilityError(f"Unknown source id(s): {sorted(unknown)}")
    if mode == MODE_ALL:
        wanted = set()  # the list means nothing in this mode
    row = _row(db, user)
    if row is None:
        row = Visibility(subject=subject_for(user), user_id=user.id if user else None, mode=mode)
        db.add(row)
    row.mode = mode
    row.sources = [VisibilitySource(source_id=sid) for sid in sorted(wanted)]
    db.commit()
    return _rule_from_row(row)


def all_rules(db: Session, users: Iterable[User]) -> list[tuple[User | None, Rule]]:
    """Guests first, then each given user, with their current (or default) rule."""
    rows = {row.subject: row for row in db.scalars(select(Visibility))}

    def lookup(user: User | None) -> Rule:
        row = rows.get(subject_for(user))
        if row is not None:
            return _rule_from_row(row)
        return DEFAULT_GUEST_RULE if user is None else DEFAULT_USER_RULE

    return [(None, lookup(None)), *((u, lookup(u)) for u in users)]
