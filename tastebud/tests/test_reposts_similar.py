"""Reposts shown once, More like this (like:<id>) and New from people you follow."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.config import Settings
from app.db import utcnow
from app.models import Creator, Follow, User, Video
from app.services import feed, reposts
from tests.conftest import csrf
from tests.test_feed import add_video, ids
from tests.test_media import AUTH, video_body

A, B, C = 0x0123456789ABCDEF, 0xFEDCBA9876543210, 0x0F0F0F0F0F0F0F0F
PRINT = f"{A:016x}{B:016x}{C:016x}"
# The same frames with a few bits different (a watermark, a re-encode).
NEAR = f"{A ^ 0b1011:016x}{B ^ 0b11:016x}{C ^ 1 << 40:016x}"
OTHER = f"{~A & (2**64 - 1):016x}{B:016x}{C:016x}"


def _register(client: TestClient, external_id: str, **overrides: Any) -> int:
    body = video_body(
        external_id,
        original_url=f"https://www.youtube.com/v/{external_id}",
        creator={"name": "Andy Cooks", "handle": "andy_cooks"},
        **overrides,
    )
    response = client.post("/internal/videos", json=body, headers=AUTH)
    assert response.status_code == 200, response.text
    return response.json()["id"]


def _group(app: FastAPI, video_id: int) -> int | None:
    with app.state.sessionmaker() as db:
        return db.get(Video, video_id).repost_group


def _watch(client: TestClient, video_id: int) -> None:
    response = client.post(
        f"/api/v1/videos/{video_id}/view", json={"watched_s": 5}, headers=csrf(client)
    )
    assert response.status_code == 200, response.text


# --- reposts ---------------------------------------------------------------------------


def test_fingerprints_match_within_a_few_bits() -> None:
    assert reposts.same_frames(PRINT, NEAR)
    assert not reposts.same_frames(PRINT, OTHER)
    assert reposts.same_length(60.0, 61.4)
    assert reposts.same_length(100.0, 104.5)  # 5% of the longer one
    assert not reposts.same_length(30.0, 32.0)


def test_registering_a_repost_groups_it(app: FastAPI, client: TestClient) -> None:
    first = _register(client, "orig", fingerprint=PRINT, duration_s=40.0)
    lone = _register(client, "lone", fingerprint=OTHER, duration_s=40.0)
    longer = _register(client, "longer", fingerprint=NEAR, duration_s=55.0)
    again = _register(client, "again", fingerprint=NEAR, duration_s=40.8)
    assert _group(app, first) == first
    assert _group(app, again) == first
    assert _group(app, lone) is None
    assert _group(app, longer) is None  # same frames, but not the same length


def test_bad_fingerprints_are_refused(client: TestClient) -> None:
    body = video_body("bad", fingerprint="xyz")
    assert client.post("/internal/videos", json=body, headers=AUTH).status_code == 422


def test_fingerprints_sent_later_join_groups(app: FastAPI, client: TestClient) -> None:
    a = _register(client, "a1", duration_s=30.0)
    b = _register(client, "b2", duration_s=30.5)
    c = _register(client, "c3", fingerprint=PRINT, duration_s=30.2)
    response = client.post(
        "/internal/fingerprints",
        json={
            "items": [
                {"platform": "youtube", "external_id": "a1", "fingerprint": NEAR},
                {"platform": "youtube", "external_id": "b2", "fingerprint": PRINT},
                {"platform": "youtube", "external_id": "gone", "fingerprint": PRINT},
            ]
        },
        headers=AUTH,
    )
    assert response.status_code == 200, response.text
    assert response.json()["updated"] == 2
    assert {_group(app, a), _group(app, b), _group(app, c)} == {a}


def test_a_video_joining_two_groups_merges_them(app: FastAPI, client: TestClient) -> None:
    # Two frames between them: x matches the middle one, which matches y, but x and y
    # are too far apart to match each other.
    mid = (A, B, C)
    x = (A ^ 0b1111111, B, C)  # 7 bits from mid
    y = (A ^ (0b1111111 << 20), B, C)  # 7 bits from mid, 14 from x
    as_print = lambda f: "".join(f"{v:016x}" for v in f)  # noqa: E731
    first = _register(client, "x", fingerprint=as_print(x), duration_s=20.0)
    second = _register(client, "y", fingerprint=as_print(y), duration_s=20.0)
    assert _group(app, first) is None and _group(app, second) is None
    third = _register(client, "mid", fingerprint=as_print(mid), duration_s=20.0)
    assert {_group(app, first), _group(app, second), _group(app, third)} == {first}


def test_main_feed_shows_a_repost_once(
    app: FastAPI, admin_client: TestClient, new_client, settings: Settings
) -> None:
    orig = _register(admin_client, "orig", fingerprint=PRINT, duration_s=40.0)
    copy = _register(admin_client, "copy", fingerprint=NEAR, duration_s=40.0)
    other = _register(admin_client, "other", fingerprint=OTHER, duration_s=40.0)
    page = ids(admin_client.get("/api/v1/feed"))
    assert other in page
    assert len({orig, copy} & set(page)) == 1

    # Seen one: the other never comes, on later pages or after a reload.
    shown = (set(page) & {orig, copy}).pop()
    hidden = ({orig, copy} - {shown}).pop()
    assert hidden not in ids(admin_client.get("/api/v1/feed", params={"exclude": str(shown)}))
    _watch(admin_client, shown)
    assert hidden not in ids(admin_client.get("/api/v1/feed"))
    # Opened on purpose (the creator's feed) it's still there.
    with app.state.sessionmaker() as db:
        creator = db.get(Video, hidden).creator_id
    assert hidden in ids(admin_client.get("/api/v1/feed", params={"filter": f"creator:{creator}"}))


# --- More like this -----------------------------------------------------------------


def test_more_like_this_ranks_by_shared_tags(
    app: FastAPI, admin_client: TestClient, settings: Settings
) -> None:
    base = add_video(admin_client, settings, "base", 10, tags=["curry", "lamb", "dinner"])
    two = add_video(admin_client, settings, "two", 5, tags=["curry", "lamb"], creator="bob")
    one = add_video(admin_client, settings, "one", 500, tags=["curry"], creator="bob")
    same_creator = add_video(admin_client, settings, "mine", 5, tags=["cake"])
    unrelated = add_video(admin_client, settings, "far", 1000, tags=["cake"], creator="bob")
    response = admin_client.get("/api/v1/feed", params={"filter": f"like:{base}"})
    got = ids(response)
    assert base not in got and unrelated not in got
    assert got.index(two) < got.index(one)
    assert set(got) == {two, one, same_creator}
    assert response.json()["title"] == "More like this"
    assert response.json()["filter"] == f"like:{base}"

    # Watched ones come after the rest; disliked ones not at all.
    _watch(admin_client, two)
    assert ids(admin_client.get("/api/v1/feed", params={"filter": f"like:{base}"}))[-1] == two
    admin_client.put(
        f"/api/v1/videos/{one}/verdict", json={"value": "dislike"}, headers=csrf(admin_client)
    )
    assert one not in ids(admin_client.get("/api/v1/feed", params={"filter": f"like:{base}"}))


def test_more_like_this_pages_by_exclusion(admin_client: TestClient, settings: Settings) -> None:
    base = add_video(admin_client, settings, "base", 10, tags=["pie"])
    others = {add_video(admin_client, settings, f"p{i}", 10 + i, tags=["pie"]) for i in range(5)}
    seen: list[int] = []
    while True:
        page = admin_client.get(
            "/api/v1/feed",
            params={"filter": f"like:{base}", "limit": 2, "exclude": ",".join(map(str, seen))},
        ).json()
        seen += [v["id"] for v in page["items"]]
        if page["next_cursor"] != "more":
            break
    assert sorted(seen) == sorted(others)


def test_more_like_this_needs_a_video_you_can_see(
    admin_client: TestClient, new_client, settings: Settings
) -> None:
    guest = new_client()
    base = add_video(admin_client, settings, "base", 10)
    assert admin_client.get("/api/v1/feed", params={"filter": "like:999"}).status_code == 404
    # Guests see no sources by default.
    assert guest.get("/api/v1/feed", params={"filter": f"like:{base}"}).status_code == 404
    # Video feed only.
    assert (
        admin_client.get("/api/v1/recipes/feed", params={"filter": f"like:{base}"}).status_code
        == 400
    )


def test_video_only_kinds_need_asking_for() -> None:
    assert feed.parse_filter("following", feed.VIDEO_KINDS) == feed.FeedFilter("following", 0)
    assert str(feed.parse_filter("like:3", feed.VIDEO_KINDS)) == "like:3"
    for raw in ("following", "like:3"):
        with pytest.raises(feed.FeedError):
            feed.parse_filter(raw)
    with pytest.raises(feed.FeedError):
        feed.parse_filter("like", feed.VIDEO_KINDS)


# --- New from people you follow ----------------------------------------------------------


def _follow(app: FastAPI, username: str, handle: str) -> None:
    with app.state.sessionmaker() as db:
        user = db.scalar(select(User).where(User.username == username))
        creator = db.scalar(select(Creator).where(Creator.handle == handle))
        db.add(Follow(user_id=user.id, creator_id=creator.id, created_at=utcnow()))
        db.commit()


def _published(app: FastAPI, video_id: int, days_ago: float) -> None:
    with app.state.sessionmaker() as db:
        db.get(Video, video_id).published_at = utcnow() - timedelta(days=days_ago)
        db.commit()


def test_new_from_people_you_follow(
    app: FastAPI, admin_client: TestClient, settings: Settings
) -> None:
    newest = add_video(admin_client, settings, "n1", 10)
    older = add_video(admin_client, settings, "n2", 1000)
    stale = add_video(admin_client, settings, "n3", 10)
    other = add_video(admin_client, settings, "x1", 10, creator="bob")
    _published(app, newest, 1)
    _published(app, older, 3)
    _published(app, stale, 40)
    _published(app, other, 1)

    count = lambda: admin_client.get("/api/v1/following/new").json()["count"]  # noqa: E731
    assert count() == 0
    assert ids(admin_client.get("/api/v1/feed", params={"filter": "following"})) == []

    _follow(app, "admin", "andy_cooks")
    assert count() == 2
    response = admin_client.get("/api/v1/feed", params={"filter": "following"})
    assert ids(response) == [newest, older]
    assert response.json()["title"] == "New from people you follow"

    _watch(admin_client, newest)
    assert count() == 1
    assert ids(admin_client.get("/api/v1/feed", params={"filter": "following"})) == [older]


def test_following_counts_a_repost_once(app: FastAPI, admin_client: TestClient) -> None:
    a = _register(admin_client, "fa", fingerprint=PRINT, duration_s=40.0)
    b = _register(admin_client, "fb", fingerprint=NEAR, duration_s=40.0)
    for video in (a, b):
        _published(app, video, 1)
    _follow(app, "admin", "andy_cooks")
    assert admin_client.get("/api/v1/following/new").json()["count"] == 1
    assert len(ids(admin_client.get("/api/v1/feed", params={"filter": "following"}))) == 1


def test_following_is_for_signed_in_users(client: TestClient) -> None:
    assert client.get("/api/v1/following/new").status_code == 401
    assert client.get("/api/v1/feed", params={"filter": "following"}).status_code == 404
