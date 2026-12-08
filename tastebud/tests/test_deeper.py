"""Experimental Go deeper: a mood is held back from the main feed at first, then let in
more and more (escalating) until it takes over after the user's set time."""

from __future__ import annotations

import random
from datetime import timedelta

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.config import Settings
from app.db import utcnow
from app.models import ExperimentSettings, Mood, Tag, User
from app.services import experiments, feed, visibility
from tests.conftest import csrf
from tests.test_experiments import me_id, put, set_experimental
from tests.test_feed import add_video, ids
from tests.test_library import entity_id


def test_the_share_escalates() -> None:
    share = experiments.deeper_share
    assert share(timedelta(0), 30) == 0
    assert share(timedelta(minutes=30), 30) == pytest.approx(1)
    assert share(timedelta(minutes=90), 30) == pytest.approx(1)
    quarter, half, three = (share(timedelta(minutes=m), 40) for m in (10, 20, 30))
    assert quarter < 0.05 < half < 0.15 < three < 0.4
    # Faster than a straight line at the end: the last quarter adds most of it.
    assert 1 - three > 0.5


def _mood(client: TestClient, app: FastAPI, tag: str) -> int:
    rules = [{"entity_type": "tag", "entity_id": entity_id(app, Tag, tag)}]
    made = client.post(
        "/api/v1/moods", json={"name": "Curry", "rules": rules}, headers=csrf(client)
    )
    assert made.status_code == 201, made.text
    return made.json()["id"]


def _shift(app: FastAPI, user_id: int, minutes: float) -> None:
    """Pretend this session started `minutes` ago and is still going."""
    with app.state.sessionmaker() as db:
        row = db.get(ExperimentSettings, user_id)
        row.deeper_started_at = utcnow() - timedelta(minutes=minutes)
        row.deeper_seen_at = utcnow()
        db.commit()


def test_go_deeper_settings_and_feed(
    app: FastAPI, admin_client: TestClient, user_client: TestClient, settings: Settings
) -> None:
    curry = [add_video(admin_client, settings, f"c{n}", 10 + n, tags=["curry"]) for n in range(3)]
    other = [add_video(admin_client, settings, f"o{n}", 1000 + n, tags=["salad"]) for n in range(3)]
    user_id = me_id(user_client)
    set_experimental(admin_client, user_id, True)
    mood = _mood(user_client, app, "curry")

    assert put(user_client, {"deeper_enabled": True}).status_code == 400  # no mood yet
    assert put(user_client, {"deeper_mood_id": 999_999}).status_code == 400
    response = put(user_client, {"deeper_enabled": True, "deeper_mood_id": mood})
    assert response.status_code == 200, response.text
    data = response.json()
    assert (data["deeper_mood_name"], data["deeper_minutes"], data["deeper_share"]) == (
        "Curry",
        30,
        0,
    )

    # A new session: the mood is held back (it only fills in once the rest runs out),
    # and its videos are marked.
    page = user_client.get("/api/v1/feed", params={"limit": 6}).json()
    order = [v["id"] for v in page["items"]]
    assert order[:3] == sorted(other, reverse=True)
    assert set(order[3:]) == set(curry)
    assert [v["deeper"] for v in page["items"]] == [False] * 3 + [True] * 3
    assert page["deeper"]["mood_id"] == mood
    assert page["deeper"]["share"] < 0.01

    # Once the time is up the mood takes over.
    _shift(app, user_id, 31)
    page = user_client.get("/api/v1/feed", params={"limit": 6}).json()
    assert [v["id"] for v in page["items"]][:3] == sorted(curry, reverse=True)
    assert page["deeper"]["share"] == pytest.approx(1)
    assert user_client.get("/api/v1/experiments").json()["deeper_share"] == pytest.approx(1)

    # After 5 minutes away it starts again.
    with app.state.sessionmaker() as db:
        db.get(ExperimentSettings, user_id).deeper_seen_at = utcnow() - timedelta(minutes=6)
        db.commit()
    assert user_client.get("/api/v1/feed").json()["deeper"]["share"] < 0.01

    # Filtered feeds aren't changed, and off means off.
    filtered = user_client.get("/api/v1/feed", params={"filter": f"mood:{mood}"}).json()
    assert filtered["deeper"] is None
    put(user_client, {"deeper_enabled": False})
    assert user_client.get("/api/v1/feed").json()["deeper"] is None
    # Turning experimental features off for the account stops it too.
    put(user_client, {"deeper_enabled": True})
    set_experimental(admin_client, user_id, False)
    assert user_client.get("/api/v1/feed").json()["deeper"] is None
    assert ids(user_client.get("/api/v1/feed"))[0] in other


def test_mixing_follows_the_share(
    app: FastAPI, admin_client: TestClient, user_client: TestClient, settings: Settings
) -> None:
    for n in range(20):
        add_video(admin_client, settings, f"c{n}", 10 + n, tags=["curry"])
        add_video(admin_client, settings, f"o{n}", 1000 + n, tags=["salad"])
    mood_id = _mood(user_client, app, "curry")
    with app.state.sessionmaker() as db:
        user = db.get(User, me_id(user_client))
        mood = db.get(Mood, mood_id)
        rule = visibility.rule_for(db, user)
        for share, low, high in ((0.0, 0, 0), (0.5, 5, 15), (1.0, 20, 20)):
            page, _ = feed.main_feed(
                db, user, rule, settings, limit=20, deeper=(mood, share), rng=random.Random(1)
            )
            inside = feed.in_mood_ids(db, mood, [v.id for v in page])
            assert low <= len(inside) <= high, share
