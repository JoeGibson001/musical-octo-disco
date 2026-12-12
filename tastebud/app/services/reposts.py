"""Reposts: the same clip uploaded more than once (by other accounts, or the same one).

The importer sends a fingerprint with each video: a 64-bit difference hash of three
small greyscale frames (a quarter, half and three quarters of the way through), as 48
hex digits. Two videos are the same clip when their lengths nearly match and every
frame's hash differs in only a few bits. Such videos share a `repost_group` (the
lowest video id in the group), and feeds of things you haven't seen show a group once:
the best placed of it, and none of it again after you've seen one.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from sqlalchemy import or_, select, update
from sqlalchemy.orm import Session, aliased

from app.models import Video

FRAMES = 3
HEX_PER_FRAME = 16
# A frame matches when its hashes differ in at most this many of their 64 bits.
MAX_BITS = 10
# Lengths match within this many seconds, or this share of the longer one.
DURATION_SLACK_S = 1.5
DURATION_SLACK_SHARE = 0.05


def frame_hashes(fingerprint: str) -> list[int]:
    return [
        int(fingerprint[i : i + HEX_PER_FRAME], 16)
        for i in range(0, FRAMES * HEX_PER_FRAME, HEX_PER_FRAME)
    ]


def same_frames(a: str, b: str) -> bool:
    return all(
        (x ^ y).bit_count() <= MAX_BITS
        for x, y in zip(frame_hashes(a), frame_hashes(b), strict=True)
    )


def slack(duration: float) -> float:
    return max(DURATION_SLACK_S, duration * DURATION_SLACK_SHARE)


def same_length(a: float, b: float) -> bool:
    return abs(a - b) <= slack(max(a, b))


def is_repost(a: Video, b: Video) -> bool:
    if not a.fingerprint or not b.fingerprint or a.duration_s is None or b.duration_s is None:
        return False
    return same_length(a.duration_s, b.duration_s) and same_frames(a.fingerprint, b.fingerprint)


def link(db: Session, video: Video) -> int | None:
    """Put the video in a group with any videos it's the same clip as (merging their
    groups if it joins two). Returns its group, or None when it has no reposts."""
    if not video.fingerprint or video.duration_s is None:
        return video.repost_group
    span = slack(video.duration_s) * 1.06  # the longer one's share can be a bit more
    others = db.scalars(
        select(Video).where(
            Video.id != video.id,
            Video.fingerprint.is_not(None),
            Video.duration_s.between(video.duration_s - span, video.duration_s + span),
        )
    )
    matches = [other for other in others if is_repost(video, other)]
    if not matches:
        return video.repost_group
    groups = {g for g in (video.repost_group, *(m.repost_group for m in matches)) if g}
    members = {video.id, *(m.id for m in matches)}
    root = min(members | groups)
    db.execute(
        update(Video)
        .where(or_(Video.id.in_(members), Video.repost_group.in_(groups or {root})))
        .values(repost_group=root)
        .execution_options(synchronize_session=False)
    )
    db.flush()
    for member in (video, *matches):
        member.repost_group = root
    return root


def set_fingerprint(db: Session, video: Video, fingerprint: str | None) -> None:
    """Store a fingerprint (lower case hex) and link the video to its reposts."""
    if not fingerprint or fingerprint == video.fingerprint:
        return
    video.fingerprint = fingerprint
    db.flush()
    link(db, video)


def unseen_clause(seen: Any) -> Any:
    """WHERE clause: the video isn't a repost of one of `seen` (video ids: a set or a
    subquery)."""
    other = aliased(Video)
    groups = select(other.repost_group).where(other.id.in_(seen), other.repost_group.is_not(None))
    return or_(Video.repost_group.is_(None), Video.repost_group.not_in(groups))


def once(videos: Iterable[Video]) -> list[Video]:
    """The videos in order, keeping only the first of each repost group."""
    kept: list[Video] = []
    groups: set[int] = set()
    for video in videos:
        if video.repost_group is not None:
            if video.repost_group in groups:
                continue
            groups.add(video.repost_group)
        kept.append(video)
    return kept
