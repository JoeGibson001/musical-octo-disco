"""What an admin, requester or limited admin may see and manage (CLAUDE.md section 7).

Super admins see everything. Everyone else with access to the request panel or the
admin page (admins and requesters) is limited to the sources their own visibility
rule allows, videos switch included: lists leave the rest out, and actions on
anything outside it act as if it doesn't exist.

A limited admin manages only accounts (and the guest and new-user settings) that see
nothing beyond their own reach, so they can't use another account to see more.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import (
    MODE_ALL,
    MODE_ALL_EXCEPT,
    MODE_ONLY,
    ROLE_SUPER_ADMIN,
    Source,
    User,
)
from app.services import sources, visibility
from app.services.visibility import Rule


class ScopeError(PermissionError):
    """Not allowed for this admin. The message is safe to show."""


def rule(db: Session, user: User) -> Rule | None:
    """None for super admins (everything), else the user's own visibility rule."""
    return None if user.is_super_admin else visibility.rule_for(db, user)


def all_source_ids(db: Session) -> set[int]:
    return set(db.scalars(select(Source.id)))


def reach(db: Session, scope: Rule | None) -> set[int]:
    """The source ids this scope can see now."""
    ids = all_source_ids(db)
    return ids if scope is None else {i for i in ids if scope.allows(i)}


def allows(scope: Rule | None, source_id: int | None) -> bool:
    if scope is None:
        return True
    return source_id is not None and scope.allows(source_id)


def _seen_by(db: Session, subject_rule: Rule) -> set[int]:
    full = visibility.with_video_sources(db, subject_rule)
    return {i for i in all_source_ids(db) if full.allows(i)}


def subject_within(db: Session, scope: Rule | None, subject: str) -> bool:
    """Whether everything this subject (guests, new users, user:<id>) sees is in reach."""
    if scope is None:
        return True
    return _seen_by(db, visibility.stored_rule(db, subject)) <= reach(db, scope)


def can_manage(db: Session, actor: User, target: User) -> bool:
    """Whether this admin can change the target account (role, enabled, password, access)."""
    if actor.is_super_admin:
        return True
    if target.is_super_admin or target.id == actor.id:
        return False
    return subject_within(db, visibility.rule_for(db, actor), visibility.subject_for(target))


def can_edit_subject(db: Session, actor: User, subject: str) -> bool:
    """Guest and new-user settings: within reach (super admins: always)."""
    if actor.is_super_admin:
        return True
    return subject_within(db, visibility.rule_for(db, actor), subject)


def check_role(actor: User, role: str | None) -> None:
    if role == ROLE_SUPER_ADMIN and not actor.is_super_admin:
        raise ScopeError("Only a super admin can make super admins.")


def fit_rule(
    db: Session, actor: User, mode: str, source_ids: Iterable[int], videos: bool, current: Rule
) -> tuple[str, list[int], bool]:
    """A visibility change by a limited admin, kept within their reach.

    The listed sources must be ones they can see. Sources out of their reach stay hidden
    from the subject ("all" becomes "all except" those), and without videos of their own
    they can't change the videos switch.
    """
    ids = set(source_ids)
    if actor.is_super_admin:
        return mode, sorted(ids), videos
    scope = visibility.rule_for(db, actor)
    mine = reach(db, scope)
    if ids - mine:
        raise visibility.VisibilityError(f"Unknown source id(s): {sorted(ids - mine)}")
    if not scope.videos:
        videos = current.videos
    outside = all_source_ids(db) - mine
    if mode == MODE_ALL and outside:
        return MODE_ALL_EXCEPT, sorted(outside), videos
    if mode == MODE_ALL_EXCEPT:
        return mode, sorted(ids | outside), videos
    return mode, sorted(ids), videos


def shown_rule(scope: Rule | None, rule_: Rule) -> Rule:
    """A visibility rule as a limited admin sees it: only sources in their reach."""
    if scope is None:
        return rule_
    return Rule(rule_.mode, frozenset(i for i in rule_.source_ids if scope.allows(i)), rule_.videos)


def clip_new_account(db: Session, actor: User, user: User) -> None:
    """An account a limited admin creates sees no more than they do."""
    if actor.is_super_admin:
        return
    scope = visibility.rule_for(db, actor)
    subject = visibility.subject_for(user)
    current = visibility.stored_rule(db, subject)
    seen = _seen_by(db, current)
    kept = seen & reach(db, scope)
    if kept == seen:
        return
    visibility.set_subject_rule(
        db, subject, user.id, MODE_ONLY, kept, current.videos and scope.videos
    )


def grant_source(db: Session, actor: User, source_id: int) -> None:
    """A source a limited admin added becomes visible to them."""
    current = visibility.stored_rule(db, visibility.subject_for(actor))
    if current.mode == visibility.MODE_ALL:
        return
    ids = set(current.source_ids)
    if current.mode == visibility.MODE_ONLY:
        ids.add(source_id)
    else:
        ids.discard(source_id)
    visibility.set_rule(db, actor, current.mode, ids, current.videos)


# --- importer lists (watches, jobs, schedule) ---------------------------------------------


class SourceLookup:
    """Which source a watch, job or rate-limit key belongs to (cached for one request)."""

    def __init__(self, db: Session) -> None:
        self.sources = sources.list_sources(db)
        self._db = db
        self._by_url: dict[str, int | None] = {}

    def for_url(self, url: str | None) -> int | None:
        if not url:
            return None
        if url not in self._by_url:
            found = sources.source_for_url(self._db, url)
            self._by_url[url] = found.id if found else None
        return self._by_url[url]

    def for_watch(self, watch: dict[str, Any]) -> int | None:
        return watch.get("source_id") or self.for_url(watch.get("url"))

    def for_key(self, key: str) -> list[int]:
        """Rate limits are keyed by platform, or host for unmatched URL watches."""
        return [
            s.id
            for s in self.sources
            if s.platform == key or sources.bare_host(s.base_url or "") == key
        ]


def _dicts(items: Any) -> list[dict[str, Any]]:
    """The importer's list items (anything else is left out)."""
    return [i for i in items if isinstance(i, dict)] if isinstance(items, list) else []


def filter_watches(
    db: Session, scope: Rule | None, watches: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    if scope is None:
        return watches
    lookup = SourceLookup(db)
    return [w for w in _dicts(watches) if allows(scope, lookup.for_watch(w))]


def filter_jobs(
    db: Session, scope: Rule | None, jobs: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    if scope is None:
        return jobs
    lookup = SourceLookup(db)
    return [j for j in _dicts(jobs) if allows(scope, lookup.for_url(j.get("url")))]


def filter_schedule(
    db: Session, scope: Rule | None, schedule: dict[str, Any], watches: list[dict[str, Any]]
) -> dict[str, Any]:
    if scope is None:
        return schedule
    lookup = SourceLookup(db)
    allowed = {w.get("id") for w in _dicts(watches) if allows(scope, lookup.for_watch(w))}
    return {
        **schedule,
        "slots": [s for s in schedule.get("slots", []) if s.get("watch_id") in allowed],
        "cooldowns": [
            c
            for c in schedule.get("cooldowns", [])
            if any(allows(scope, i) for i in lookup.for_key(c.get("source_key", "")))
        ],
    }


def key_allowed(db: Session, scope: Rule | None, key: str) -> bool:
    return scope is None or any(allows(scope, i) for i in SourceLookup(db).for_key(key))
