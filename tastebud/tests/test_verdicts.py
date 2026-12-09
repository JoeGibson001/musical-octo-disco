"""Verdicts, scoring, the watched rule, the Liked collection and the ranked feed."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.config import Settings
from app.models import Collection, CollectionItem, Creator, Score, Tag, User, Video
from app.services import ranking, scoring
from tests.conftest import csrf
from tests.test_feed import add_video, ids

# --- scoring formulas ----------------------------------------------------------


def test_creator_score_is_a_smoothed_ratio() -> None:
    assert scoring.creator_score(0, 0) == 0.5
    assert scoring.creator_score(1, 0) == pytest.approx(2 / 3)
    assert scoring.creator_score(0, 1) == pytest.approx(1 / 3)
    assert scoring.creator_score(8, 0) == pytest.approx(0.9)


def test_tag_score_saturates() -> None:
    assert scoring.tag_score(0) == 0
    assert scoring.tag_score(3) == pytest.approx(0.5)
    assert 0.9 < scoring.tag_score(30) < 1


def test_preference_blends_creator_and_best_tags() -> None:
    assert scoring.preference(None, []) == pytest.approx(0.3)  # neutral creator, no tags
    best_three = scoring.preference(1.0, [0.1, 0.9, 0.6, 0.6])
    assert best_three == pytest.approx(0.6 + 0.4 * (0.9 + 0.6 + 0.6) / 3)


# --- popularity ---------------------------------------------------------------------


NOW = datetime(2026, 12, 5, tzinfo=UTC)


def test_young_video_beats_old_video_with_more_views() -> None:
    young = ranking.raw_popularity(200_000, None, None, NOW - timedelta(days=2), None, NOW)
    old = ranking.raw_popularity(1_000_000, None, None, NOW - timedelta(days=730), None, NOW)
    assert young > old


def test_engagement_adds_a_bonus_and_age_has_a_floor() -> None:
    plain = ranking.raw_popularity(10_000, 0, 0, NOW - timedelta(days=10), None, NOW)
    engaged = ranking.raw_popularity(10_000, 800, 100, NOW - timedelta(days=10), None, NOW)
    assert engaged > plain
    an_hour = ranking.raw_popularity(1000, None, None, NOW - timedelta(hours=1), None, NOW)
    two_days = ranking.raw_popularity(1000, None, None, NOW - timedelta(days=2), None, NOW)
    assert an_hour == pytest.approx(two_days)
    assert ranking.raw_popularity(None, 5, 5, NOW, None, NOW) is None


def test_percentiles() -> None:
    assert ranking.percentiles({}) == {}
    assert ranking.percentiles({1: 5.0}) == {1: 1.0}
    assert ranking.percentiles({1: 1.0, 2: 2.0, 3: 3.0}) == {1: 0.0, 2: 0.5, 3: 1.0}
    assert ranking.percentiles({1: 1.0, 2: 1.0, 3: 3.0}) == {1: 0.25, 2: 0.25, 3: 1.0}


def test_popularity_is_normalised_within_each_source(
    app: FastAPI, admin_client: TestClient, settings: Settings
) -> None:
    big = add_video(admin_client, settings, "big", 5_000_000)
    small = add_video(admin_client, settings, "small", 1_000)
    tiny_site = add_video(admin_client, settings, "t1", 50, platform="tiktok")
    tiny_site2 = add_video(admin_client, settings, "t2", 10, platform="tiktok")
    with app.state.sessionmaker() as db:
        pop = {v.id: v.popularity for v in db.scalars(select(Video))}
    assert pop[big] == 1.0 and pop[small] == 0.0
    # The best video on a small site is as popular as the best on a big one.
    assert pop[tiny_site] == 1.0 and pop[tiny_site2] == 0.0


def test_missing_metrics_get_the_source_median(
    app: FastAPI, admin_client: TestClient, settings: Settings
) -> None:
    for i, views in enumerate((10, 100, 1000)):
        add_video(admin_client, settings, f"m{i}", views)
    none = add_video(admin_client, settings, "none", 0)
    with app.state.sessionmaker() as db:
        video = db.get(Video, none)
        video.view_count = None
        db.commit()
        ranking.recompute_popularity(db)
        assert db.get(Video, none).popularity == pytest.approx(0.5)


# --- verdicts over the API ---------------------------------------------------------


def verdict(client: TestClient, video_id: int, value: str | None):
    if value is None:
        return client.delete(f"/api/v1/videos/{video_id}/verdict", headers=csrf(client))
    return client.put(
        f"/api/v1/videos/{video_id}/verdict", json={"value": value}, headers=csrf(client)
    )


def scores(app: FastAPI, username: str) -> dict[tuple[str, str], tuple[int, int]]:
    with app.state.sessionmaker() as db:
        user = db.scalar(select(User).where(User.username == username))
        out = {}
        for s in db.scalars(select(Score).where(Score.user_id == user.id)):
            model = Creator if s.entity_type == "creator" else Tag
            name = db.get(model, s.entity_id).name
            out[(s.entity_type, name)] = (s.likes, s.dislikes)
        return out


def liked_ids(app: FastAPI, username: str) -> list[int]:
    with app.state.sessionmaker() as db:
        user = db.scalar(select(User).where(User.username == username))
        liked = db.scalar(
            select(Collection).where(Collection.user_id == user.id, Collection.kind == "liked")
        )
        return [
            i.video_id
            for i in db.scalars(
                select(CollectionItem).where(CollectionItem.collection_id == liked.id)
            )
        ]


def test_new_users_get_liked_and_favourites(app: FastAPI, user_client: TestClient) -> None:
    with app.state.sessionmaker() as db:
        for username in ("admin", "alice"):
            user = db.scalar(select(User).where(User.username == username))
            kinds = {
                c.kind: c.name
                for c in db.scalars(select(Collection).where(Collection.user_id == user.id))
            }
            assert kinds == {"liked": "Liked", "favourites": "Favourites"}


def test_like_scores_creator_and_every_tag(
    app: FastAPI, admin_client: TestClient, user_client: TestClient, settings: Settings
) -> None:
    vid = add_video(admin_client, settings, "a", 10, tags=["pasta", "italian"])
    response = verdict(user_client, vid, "like")
    assert response.status_code == 200
    assert response.json() == {"video_id": vid, "verdict": "like", "previous": None}
    assert scores(app, "alice") == {
        ("creator", "Andy_Cooks"): (1, 0),
        ("tag", "pasta"): (1, 0),
        ("tag", "italian"): (1, 0),
    }
    assert liked_ids(app, "alice") == [vid]
    assert scores(app, "admin") == {}  # per user


def test_dislike_hits_the_creator_only(
    app: FastAPI, admin_client: TestClient, user_client: TestClient, settings: Settings
) -> None:
    vid = add_video(admin_client, settings, "a", 10, tags=["pasta"])
    verdict(user_client, vid, "dislike")
    assert scores(app, "alice") == {("creator", "Andy_Cooks"): (0, 1)}
    assert liked_ids(app, "alice") == []


def test_changing_and_removing_a_verdict_reverses_it(
    app: FastAPI, admin_client: TestClient, user_client: TestClient, settings: Settings
) -> None:
    vid = add_video(admin_client, settings, "a", 10, tags=["pasta"])
    verdict(user_client, vid, "like")
    changed = verdict(user_client, vid, "dislike").json()
    assert changed["previous"] == "like"
    assert scores(app, "alice") == {("creator", "Andy_Cooks"): (0, 1), ("tag", "pasta"): (0, 0)}
    assert liked_ids(app, "alice") == []

    removed = verdict(user_client, vid, None).json()
    assert removed == {"video_id": vid, "verdict": None, "previous": "dislike"}
    assert scores(app, "alice") == {("creator", "Andy_Cooks"): (0, 0), ("tag", "pasta"): (0, 0)}
    # Same verdict twice changes nothing.
    verdict(user_client, vid, "like")
    verdict(user_client, vid, "like")
    assert scores(app, "alice")[("tag", "pasta")] == (1, 0)


def test_verdict_shows_in_feed_items_and_video(
    admin_client: TestClient, user_client: TestClient, settings: Settings
) -> None:
    vid = add_video(admin_client, settings, "a", 10, tags=["pasta"])
    assert user_client.get(f"/api/v1/videos/{vid}").json()["verdict"] is None
    verdict(user_client, vid, "like")
    assert user_client.get(f"/api/v1/videos/{vid}").json()["verdict"] == "like"
    tag_id = user_client.get(f"/api/v1/videos/{vid}").json()["tags"][0]["id"]
    filtered = user_client.get("/api/v1/feed", params={"filter": f"tag:{tag_id}"}).json()
    assert filtered["items"][0]["verdict"] == "like"


def test_guests_cannot_judge_or_record_views(
    app: FastAPI, admin_client: TestClient, settings: Settings
) -> None:
    vid = add_video(admin_client, settings, "a", 10)
    guest = TestClient(app)
    assert verdict(guest, vid, "like").status_code == 401
    assert guest.post(f"/api/v1/videos/{vid}/view", json={"watched_s": 5}).status_code == 401
    assert guest.get("/api/v1/scores").status_code == 401


def test_cannot_judge_hidden_or_missing_videos(
    app: FastAPI, admin_client: TestClient, user_client: TestClient, settings: Settings
) -> None:
    vid = add_video(admin_client, settings, "a", 10)
    alice = user_client.get("/api/v1/auth/me").json()["user"]["id"]
    admin_client.put(
        f"/api/v1/admin/visibility/users/{alice}",
        json={"mode": "only", "source_ids": []},
        headers=csrf(admin_client),
    )
    assert verdict(user_client, vid, "like").status_code == 404
    assert verdict(user_client, 99999, "like").status_code == 404
    bad = user_client.put(
        f"/api/v1/videos/{vid}/verdict", json={"value": "love"}, headers=csrf(user_client)
    )
    assert bad.status_code == 422


# --- watched rule and the main feed -------------------------------------------------


def view(client: TestClient, video_id: int, seconds: float, completed: bool = False):
    return client.post(
        f"/api/v1/videos/{video_id}/view",
        json={"watched_s": seconds, "completed": completed},
        headers=csrf(client),
    )


def test_watched_after_a_verdict_or_enough_play(
    admin_client: TestClient, user_client: TestClient, settings: Settings
) -> None:
    a = add_video(admin_client, settings, "a", 30)
    b = add_video(admin_client, settings, "b", 20)
    c = add_video(admin_client, settings, "c", 10)
    assert ids(user_client.get("/api/v1/feed")) == [a, b, c]

    assert view(user_client, a, 2.0).json() == {"video_id": a, "watched": False}
    assert ids(user_client.get("/api/v1/feed")) == [a, b, c]
    assert view(user_client, a, 3.0).json()["watched"] is True
    # A shorter later view doesn't undo it.
    assert view(user_client, a, 1.0).json()["watched"] is True
    verdict(user_client, b, "dislike")
    assert ids(user_client.get("/api/v1/feed")) == [c]
    # Watched videos stay reachable directly and in filtered feeds.
    assert user_client.get(f"/api/v1/videos/{a}").status_code == 200
    # Other users still see everything.
    assert ids(admin_client.get("/api/v1/feed")) == [a, b, c]


def test_scrolled_past_counts_as_watched(
    admin_client: TestClient, user_client: TestClient, settings: Settings
) -> None:
    a = add_video(admin_client, settings, "a", 30)
    b = add_video(admin_client, settings, "b", 20)
    response = user_client.post(
        f"/api/v1/videos/{a}/view",
        json={"watched_s": 0, "passed": True},
        headers=csrf(user_client),
    )
    assert response.json() == {"video_id": a, "watched": True}
    # It doesn't come back when the feed is loaded again, and shows in history.
    assert ids(user_client.get("/api/v1/feed")) == [b]
    assert ids(user_client.get("/api/v1/feed", params={"filter": "history"})) == [a]


def test_completed_counts_as_watched(
    admin_client: TestClient, user_client: TestClient, settings: Settings
) -> None:
    a = add_video(admin_client, settings, "a", 30)
    assert view(user_client, a, 1.0, completed=True).json()["watched"] is True
    assert ids(user_client.get("/api/v1/feed")) == []


def test_guest_feed_ignores_taste_and_uses_exclude(
    app: FastAPI, admin_client: TestClient, settings: Settings
) -> None:
    a = add_video(admin_client, settings, "a", 30)
    b = add_video(admin_client, settings, "b", 20)
    with app.state.sessionmaker() as db:
        yt = db.get(Video, a).source_id
    admin_client.put(
        "/api/v1/admin/visibility/guest",
        json={"mode": "only", "source_ids": [yt]},
        headers=csrf(admin_client),
    )
    guest = TestClient(app)
    assert ids(guest.get("/api/v1/feed")) == [a, b]
    assert ids(guest.get("/api/v1/feed", params={"exclude": str(a)})) == [b]


def test_taste_leans_the_ranking(
    app: FastAPI, admin_client: TestClient, user_client: TestClient, settings: Settings
) -> None:
    liked_one = add_video(admin_client, settings, "seed", 5, creator="fave_cook", tags=["pie"])
    favourite = add_video(admin_client, settings, "fav", 5, creator="fave_cook", tags=["pie"])
    other = add_video(admin_client, settings, "other", 5, creator="someone", tags=["salad"])
    with app.state.sessionmaker() as db:
        db.get(Video, favourite).popularity = 0.58
        db.get(Video, other).popularity = 0.60
        db.get(Video, liked_one).popularity = 0.10
        db.commit()
    assert ids(user_client.get("/api/v1/feed"))[:2] == [other, favourite]
    verdict(user_client, liked_one, "like")
    # Liking the creator and tag lifts their other video above a slightly more popular one.
    assert ids(user_client.get("/api/v1/feed")) == [favourite, other]
    # A guest-style popularity order is unchanged for someone with no taste yet.
    assert ids(admin_client.get("/api/v1/feed"))[:2] == [other, favourite]


def test_scores_endpoint(
    admin_client: TestClient, user_client: TestClient, settings: Settings
) -> None:
    a = add_video(admin_client, settings, "a", 10, tags=["pasta"], creator="good_cook")
    b = add_video(admin_client, settings, "b", 10, tags=["pasta", "pie"], creator="good_cook")
    c = add_video(admin_client, settings, "c", 10, tags=["salad"], creator="bad_cook")
    verdict(user_client, a, "like")
    verdict(user_client, b, "like")
    verdict(user_client, c, "dislike")
    creators = user_client.get("/api/v1/scores", params={"type": "creator"}).json()
    assert [(s["name"], s["likes"], s["dislikes"]) for s in creators] == [
        ("Good_Cook", 2, 0),
        ("Bad_Cook", 0, 1),
    ]
    assert creators[0]["score"] == pytest.approx(0.75)
    tags = user_client.get("/api/v1/scores", params={"type": "tag"}).json()
    assert [(s["name"], s["likes"]) for s in tags] == [("pasta", 2), ("pie", 1)]
    assert user_client.get("/api/v1/scores", params={"type": "mood"}).status_code == 422
