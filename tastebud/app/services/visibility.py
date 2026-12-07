"""Source visibility per viewer (CLAUDE.md section 8).

Each subject (guests, or one user) has a mode:
  all         every source, including ones added later
  all_except  every source except the listed ones (new sources visible)
  only        only the listed sources (new sources hidden until added)

and a videos switch: off means recipes only. Every video source is then hidden from
that viewer whatever the mode says (so the video feed, files, collections and moods
all leave videos out), and the app opens on Recipes.

No row means the default: `all` with videos for users, `only` with no sources (and
videos on) for guests. The 'new_users' row is a template: an admin's new account
starts with a copy of it. Admin screens ignore visibility; the player always applies
the viewer's own rule.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field, replace

from sqlalchemy import ColumnElement, and_, false, select, true
from sqlalchemy.orm import Session

from app.models import (
    MODE_ALL,
    MODE_ALL_EXCEPT,
    MODE_ONLY,
    MODES,
    SUBJECT_GUEST,
    SUBJECT_NEW_USERS,
    Source,
    User,
    Visibility,
    VisibilitySource,
)

SOURCE_KIND_VIDEO = "video"


class VisibilityError(ValueError):
    pass


@dataclass(frozen=True)
class Rule:
    mode: str
    source_ids: frozenset[int] = field(default_factory=frozenset)
    videos: bool = True
    # With videos off: the video sources to hide (filled in by rule_for).
    video_source_ids: frozenset[int] = field(default_factory=frozenset)

    def _mode_allows(self, source_id: int) -> bool:
        if self.mode == MODE_ALL:
            return True
        if self.mode == MODE_ALL_EXCEPT:
            return source_id not in self.source_ids
        return source_id in self.source_ids

    def allows(self, source_id: int) -> bool:
        if not self.videos and source_id in self.video_source_ids:
            return False
        return self._mode_allows(source_id)

    def _mode_clause(self, column: ColumnElement[int]) -> ColumnElement[bool]:
        if self.mode == MODE_ALL:
            return true()
        if self.mode == MODE_ALL_EXCEPT:
            return column.not_in(self.source_ids) if self.source_ids else true()
        return column.in_(self.source_ids) if self.source_ids else false()

    def clause(self, column: ColumnElement[int]) -> ColumnElement[bool]:
        """A WHERE condition on a source_id column."""
        if not self.videos and self.video_source_ids:
            return and_(column.not_in(self.video_source_ids), self._mode_clause(column))
        return self._mode_clause(column)


DEFAULT_USER_RULE = Rule(MODE_ALL)
DEFAULT_GUEST_RULE = Rule(MODE_ONLY)


def subject_for(user: User | None) -> str:
    return SUBJECT_GUEST if user is None else f"user:{user.id}"


def _row(db: Session, subject: str) -> Visibility | None:
    return db.scalar(select(Visibility).where(Visibility.subject == subject))


def _rule_from_row(row: Visibility) -> Rule:
    return Rule(row.mode, frozenset(s.source_id for s in row.sources), row.videos)


def _default(subject: str) -> Rule:
    return DEFAULT_GUEST_RULE if subject == SUBJECT_GUEST else DEFAULT_USER_RULE


def stored_rule(db: Session, subject: str) -> Rule:
    """The rule as set (or the default), without the video sources worked out."""
    row = _row(db, subject)
    return _rule_from_row(row) if row is not None else _default(subject)


def _with_video_sources(db: Session, rule: Rule) -> Rule:
    if rule.videos:
        return rule
    ids = frozenset(db.scalars(select(Source.id).where(Source.kind == SOURCE_KIND_VIDEO)))
    return replace(rule, video_source_ids=ids)


def rule_for(db: Session, user: User | None) -> Rule:
    """The rule a viewer's feeds and files follow."""
    return _with_video_sources(db, stored_rule(db, subject_for(user)))


def videos_allowed(db: Session, user: User | None) -> bool:
    return stored_rule(db, subject_for(user)).videos


def set_subject_rule(
    db: Session,
    subject: str,
    user_id: int | None,
    mode: str,
    source_ids: Iterable[int],
    videos: bool = True,
) -> Rule:
    if mode not in MODES:
        raise VisibilityError(f"Unknown mode {mode!r}.")
    wanted = set(source_ids)
    if wanted:
        known = set(db.scalars(select(Source.id).where(Source.id.in_(wanted))))
        if unknown := wanted - known:
            raise VisibilityError(f"Unknown source id(s): {sorted(unknown)}")
    if mode == MODE_ALL:
        wanted = set()  # the list means nothing in this mode
    row = _row(db, subject)
    if row is None:
        row = Visibility(subject=subject, user_id=user_id, mode=mode)
        db.add(row)
    row.mode = mode
    row.videos = videos
    row.sources = [VisibilitySource(source_id=sid) for sid in sorted(wanted)]
    db.commit()
    return _rule_from_row(row)


def set_rule(
    db: Session, user: User | None, mode: str, source_ids: Iterable[int], videos: bool = True
) -> Rule:
    return set_subject_rule(
        db, subject_for(user), user.id if user else None, mode, source_ids, videos
    )


def new_user_rule(db: Session) -> Rule:
    """What a new account starts with."""
    return stored_rule(db, SUBJECT_NEW_USERS)


def set_new_user_rule(db: Session, mode: str, source_ids: Iterable[int], videos: bool) -> Rule:
    return set_subject_rule(db, SUBJECT_NEW_USERS, None, mode, source_ids, videos)


def apply_new_user_rule(db: Session, user: User) -> None:
    """Give a new account a copy of the new-user settings (if an admin has set them)."""
    template = _row(db, SUBJECT_NEW_USERS)
    if template is None:
        return
    db.add(
        Visibility(
            subject=subject_for(user),
            user_id=user.id,
            mode=template.mode,
            videos=template.videos,
            sources=[VisibilitySource(source_id=s.source_id) for s in template.sources],
        )
    )


def all_rules(db: Session, users: Iterable[User]) -> list[tuple[User | None, Rule]]:
    """Guests first, then each given user, with their current (or default) rule."""
    rows = {row.subject: row for row in db.scalars(select(Visibility))}

    def lookup(user: User | None) -> Rule:
        row = rows.get(subject_for(user))
        if row is not None:
            return _rule_from_row(row)
        return DEFAULT_GUEST_RULE if user is None else DEFAULT_USER_RULE

    return [(None, lookup(None)), *((u, lookup(u)) for u in users)]
