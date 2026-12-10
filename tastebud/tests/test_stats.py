"""The Stats screen: periods in Sydney time, totals and the trend, top creators, tags,
moods and obsessions, and names that follow visibility."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select, update

from app.config import Settings
from app.models import ObsessionCount, ObsessionStart, User, Verdict
from app.services import stats
from tests.conftest import csrf
from tests.test_feed import add_video, source_id
from tests.test_recipes import add_recipe, verdict
from tests.test_search_feed import creator_id, judge, tag_id

# Thursday 10 Dec 2026, 9 pm in Sydney (AEDT, UTC+11).
NOW = datetime(2026, 12, 10, 10, 0, tzinfo=UTC)


def test_periods_are_sydney_time() -> None:
    week = stats.span_for("week", 0, NOW)
    assert week.label == "This week"
    assert week.start.date() == date(2026, 12, 7) and week.start.utcoffset() == timedelta(hours=11)
    assert [b.label for b in week.buckets] == ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
    assert stats.span_for("week", 1, NOW).label == "Last week"
    assert stats.span_for("week", 2, NOW).label == "23 Nov 2026 to 29 Nov 2026"

    month = stats.span_for("month", 0, NOW)
    assert month.label == "December 2026" and len(month.buckets) == 31
    assert stats.span_for("month", 10, NOW).label == "February 2026"
    assert len(stats.span_for("month", 10, NOW).buckets) == 28

    year = stats.span_for("year", 1, NOW)
    assert year.label == "2025" and len(year.buckets) == 12
    # Winter: Sydney is UTC+10.
    assert year.buckets[6].start.utcoffset() == timedelta(hours=10)

    everything = stats.span_for("all", 0, NOW, first=datetime(2026, 10, 3, tzinfo=UTC))
    assert [b.label for b in everything.buckets] == ["Oct 2026", "Nov", "Dec"]
    long_ago = stats.span_for("all", 0, NOW, first=datetime(2020, 5, 1, tzinfo=UTC))
    assert long_ago.buckets[0].label == "2020" and len(long_ago.buckets) == 7

    with pytest.raises(stats.StatsError):
        stats.span_for("fortnight", 0, NOW)


def test_streaks() -> None:
    today = date(2026, 12, 10)
    days = {today - timedelta(days=n) for n in (1, 2, 3, 7, 8, 9, 10, 11)}
    # Today isn't over yet, so a run up to yesterday still counts.
    assert stats.streaks(days, today) == (3, 5)
    assert stats.streaks(days | {today}, today) == (4, 5)
    assert stats.streaks({today - timedelta(days=5)}, today) == (0, 1)
    assert stats.streaks(set(), today) == (0, 0)


def test_stats_need_an_account(client: TestClient) -> None:
    assert client.get("/api/v1/stats").status_code == 401


def test_week_stats(app: FastAPI, admin_client: TestClient, settings: Settings) -> None:
    h = csrf(admin_client)
    a = add_video(admin_client, settings, "a", 1000, tags=["pasta", "chicken"])
    b = add_video(admin_client, settings, "b", 900, tags=["pasta"])
    c = add_video(admin_client, settings, "c", 800, tags=["curry"], creator="rita")
    judge(admin_client, a, "like")
    judge(admin_client, b, "like")
    judge(admin_client, c, "dislike")
    for video_id in (a, b, c):
        admin_client.post(
            f"/api/v1/videos/{video_id}/view",
            json={"watched_s": 20, "completed": False},
            headers=h,
        )
    assert admin_client.put(f"/api/v1/videos/{a}/favourite", headers=h).status_code == 200
    recipe = add_recipe(admin_client, settings, "potatoes")
    assert verdict(admin_client, recipe, "like").status_code == 200
    pasta = tag_id(app, "pasta")
    mood = admin_client.post(
        "/api/v1/moods",
        json={"name": "Pasta", "icon": "P", "rules": [{"entity_type": "tag", "entity_id": pasta}]},
        headers=h,
    )
    assert mood.status_code == 201, mood.text
    andy = creator_id(app, "andy_cooks")
    with app.state.sessionmaker() as db:
        admin = db.scalar(select(User).where(User.role == "superadmin"))
        db.add(ObsessionStart(user_id=admin.id, creator_id=andy, started_at=datetime.now(UTC)))
        db.add(ObsessionCount(user_id=admin.id, creator_id=andy, times=3))
        db.commit()

    body = admin_client.get("/api/v1/stats?period=week").json()
    t = body["totals"]
    assert (t["video_likes"], t["video_dislikes"], t["recipe_likes"]) == (2, 1, 1)
    assert t["likes"] == 3 and t["seen"] == 3 and t["watch_seconds"] == 60
    assert t["favourites"] == 1 and t["obsessions"] == 1 and t["active_days"] == 1
    assert t["like_rate"] == 0.75
    assert body["label"] == "This week" and len(body["trend"]) == 7
    assert sum(bar["likes"] for bar in body["trend"]) == 3
    assert sum(bar["seen"] for bar in body["trend"]) == 3
    assert body["previous"]["likes"] == 0 and body["previous_label"] == "last week"
    assert body["habits"]["streak"] == 1 and body["habits"]["busiest_day"]

    creators = [(x["name"], x["likes"], x["seen"]) for x in body["creators"]]
    assert creators == [("Andy_Cooks", 2, 2), ("Nagi", 1, 0), ("Rita", 0, 1)]
    tags = {x["name"]: x["likes"] for x in body["tags"]}
    assert tags["pasta"] == 2 and tags["chicken"] == 1 and "curry" not in tags
    assert [(m["name"], m["likes"]) for m in body["moods"]] == [("Pasta", 2)]
    assert [(o["name"], o["times"]) for o in body["obsessions"]] == [("Andy_Cooks", 1)]
    assert {(i["kind"], i["id"]) for i in body["liked"]} == {
        ("video", a),
        ("video", b),
        ("recipe", recipe),
    }
    assert body["liked_collection_id"] and body["favourites_collection_id"]

    # All time counts every obsession, from before the log too.
    everything = admin_client.get("/api/v1/stats?period=all").json()
    assert everything["totals"]["obsessions"] == 3
    assert everything["obsessions"][0]["times"] == 3
    assert everything["previous"] is None and everything["has_earlier"] is False

    assert admin_client.get("/api/v1/stats?period=fortnight").status_code == 400
    assert admin_client.get("/api/v1/stats?offset=-1").status_code == 422


def test_last_week_and_comparisons(
    app: FastAPI, admin_client: TestClient, settings: Settings
) -> None:
    old = add_video(admin_client, settings, "old", 1000)
    new = add_video(admin_client, settings, "new", 900)
    judge(admin_client, old, "like")
    judge(admin_client, new, "like")
    with app.state.sessionmaker() as db:
        week_ago = datetime.now(UTC) - timedelta(days=7)
        db.execute(
            update(Verdict)
            .where(Verdict.video_id == old)
            .values(created_at=week_ago, updated_at=week_ago)
        )
        db.commit()
    this_week = admin_client.get("/api/v1/stats?period=week").json()
    assert this_week["totals"]["likes"] == 1
    assert this_week["previous"]["likes"] == 1
    assert this_week["has_earlier"] is True and this_week["has_later"] is False
    last_week = admin_client.get("/api/v1/stats?period=week&offset=1").json()
    assert last_week["label"] == "Last week" and last_week["totals"]["likes"] == 1
    assert last_week["has_later"] is True
    assert [v["id"] for v in last_week["liked"]] == [old]


def test_stats_name_only_what_you_can_see(
    app: FastAPI, admin_client: TestClient, user_client: TestClient, settings: Settings
) -> None:
    mine = add_video(admin_client, settings, "v1", 1000, tags=["pasta"])
    theirs = add_video(
        admin_client, settings, "o1", 5, platform="vimeo", tags=["secret"], creator="other"
    )
    judge(user_client, mine, "like")
    judge(user_client, theirs, "like")
    alice = user_client.get("/api/v1/auth/me").json()["user"]["id"]
    response = admin_client.put(
        f"/api/v1/admin/visibility/users/{alice}",
        json={"mode": "only", "source_ids": [source_id(app, "youtube")]},
        headers=csrf(admin_client),
    )
    assert response.status_code == 200, response.text
    body = user_client.get("/api/v1/stats").json()
    # Both likes count (they're yours), but only what you can see is named or shown.
    assert body["totals"]["likes"] == 2
    assert [c["name"] for c in body["creators"]] == ["Andy_Cooks"]
    assert [t["name"] for t in body["tags"]] == ["pasta"]
    assert [i["id"] for i in body["liked"]] == [mine]
