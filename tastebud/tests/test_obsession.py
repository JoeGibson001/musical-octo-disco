"""Experimental obsession mode: after a pick, one creator is the only one in the feed until
midnight (watched and liked videos too, looping in a shuffle), nothing else opens, and the
app keeps asking the importer for more of them."""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.config import Settings
from app.db import utcnow
from app.models import ExperimentSettings
from app.services import experiments
from app.services.importer_client import ImporterClient
from tests.conftest import csrf
from tests.test_experiments import me_id, put, set_experimental
from tests.test_feed import add_video
from tests.test_recipes import add_recipe


@pytest.fixture
def importer(app: FastAPI) -> dict[str, Any]:
    """A fake importer: records one-off imports; jobs report state["status"]."""
    state: dict[str, Any] = {"imports": [], "status": "queued"}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST" and request.url.path == "/api/import":
            state["imports"].append(json.loads(request.content))
            return httpx.Response(202, json={"id": 70 + len(state["imports"]), "status": "queued"})
        if request.url.path.startswith("/api/jobs/"):
            job = {"id": 1, "status": state["status"], **state.get("job", {})}
            return httpx.Response(200, json=job)
        return httpx.Response(404, json={"detail": "Not found"})

    app.state.importer = ImporterClient(
        "http://importer", "t", transport=httpx.MockTransport(handler)
    )
    return state


def judge(client: TestClient, video_id: int, value: str) -> None:
    response = client.put(
        f"/api/v1/videos/{video_id}/verdict", json={"value": value}, headers=csrf(client)
    )
    assert response.status_code == 200, response.text


def obsess(client: TestClient, video_id: int) -> httpx.Response:
    return client.post(
        "/api/v1/experiments/obsession", json={"video_id": video_id}, headers=csrf(client)
    )


def feed_ids(client: TestClient, exclude: list[int] | None = None) -> list[int]:
    query = f"?exclude={','.join(map(str, exclude))}" if exclude else ""
    response = client.get(f"/api/v1/feed{query}")
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["next_cursor"] == "more"
    assert data["obsession"]["name"] == "@andy_cooks"
    return [item["id"] for item in data["items"]]


def shift(app: FastAPI, user_id: int, **changes: Any) -> None:
    with app.state.sessionmaker() as db:
        row = db.get(ExperimentSettings, user_id)
        assert row is not None
        for name, value in changes.items():
            setattr(row, name, value)
        db.commit()


def test_obsession_mode(
    app: FastAPI,
    admin_client: TestClient,
    user_client: TestClient,
    settings: Settings,
    importer: dict[str, Any],
) -> None:
    liked, watched, disliked = (
        add_video(admin_client, settings, f"a{i}", 1000 * (3 - i)) for i in range(3)
    )
    other = add_video(admin_client, settings, "b1", 5000, creator="nagi")
    recipe = add_recipe(admin_client, settings, "pie")
    user_id = me_id(user_client)
    assert obsess(user_client, liked).status_code == 403
    set_experimental(admin_client, user_id, True)
    # Not until it's turned on in Settings.
    assert obsess(user_client, liked).status_code == 400

    # Cook one and obsession mode both ask after a few likes: one at a time.
    assert put(user_client, {"cook_enabled": True}).json()["cook_enabled"] is True
    data = put(user_client, {"obsession_enabled": True, "obsession_every": 4}).json()
    assert data["obsession_enabled"] is True
    assert data["cook_enabled"] is False
    assert data["obsession"] is None

    judge(user_client, liked, "like")
    judge(user_client, disliked, "dislike")
    user_client.post(
        f"/api/v1/videos/{watched}/view",
        json={"watched_s": 5, "completed": True},
        headers=csrf(user_client),
    )
    assert obsess(user_client, 999_999).status_code == 404
    response = obsess(user_client, liked)
    assert response.status_code == 200, response.text
    obsession = response.json()["obsession"]
    assert obsession["name"] == "@andy_cooks"
    assert obsession["avatar_url"].startswith("/media/avatars/")
    # It starts fetching more of them straight away.
    assert importer["imports"] == [
        {
            "url": "https://www.youtube.com/@andy_cooks/shorts",
            "limit": settings.request_import_limit,
            "origin": "obsession",
            "requested_by": "alice",
        }
    ]
    assert obsess(user_client, other).status_code == 409

    # Only them: watched and liked ones too, never disliked ones.
    first = feed_ids(user_client)
    assert sorted(first) == sorted([liked, watched])
    # A new one of theirs comes first.
    fresh = add_video(admin_client, settings, "a9", 10)
    assert feed_ids(user_client, first)[0] == fresh
    assert feed_ids(user_client)[0] == fresh

    shown = [*first, fresh]
    again = feed_ids(user_client, shown)
    # Once the app has them all, it loops: a full page of shuffles, where none comes back
    # within 2 of being shown (there are only 3).
    assert len(again) == 10
    assert set(again) <= {liked, watched, fresh}
    order = [*shown, *again]
    for i in range(len(shown), len(order)):
        assert order[i] not in order[i - 2 : i], order

    # Nothing else opens until midnight.
    for path in (
        "/api/v1/feed?filter=history",
        f"/api/v1/videos/{other}",
        f"/media/videos/{other}",
        f"/media/thumbs/{other}",
        "/api/v1/recipes/feed",
        f"/api/v1/recipes/{recipe}",
        "/api/v1/recipes/categories",
        f"/media/recipe-thumbs/{recipe}",
    ):
        response = user_client.get(path)
        assert response.status_code == 423, path
        assert response.json()["detail"]["code"] == "obsession"
        assert response.json()["detail"]["name"] == "@andy_cooks"
    assert user_client.get(f"/api/v1/videos/{liked}").status_code == 200
    assert user_client.get(f"/media/videos/{liked}").status_code in (200, 206)

    # Locked until midnight, and cook one can't come back on.
    assert put(user_client, {"obsession_enabled": False}).status_code == 409
    assert put(user_client, {"obsession_every": 6}).status_code == 409
    assert put(user_client, {"cook_enabled": True}).status_code == 409
    assert put(user_client, {"fade_enabled": True}).status_code == 200
    # Nobody else is affected.
    assert other in [v["id"] for v in admin_client.get("/api/v1/feed").json()["items"]]

    # Fetching more: not while the last fetch is still going, then twice as deep.
    feed_ids(user_client)
    assert len(importer["imports"]) == 1
    importer["status"] = "done"
    shift(app, user_id, obsession_fetched_at=utcnow() - timedelta(minutes=4))
    feed_ids(user_client)
    assert importer["imports"][-1]["limit"] == settings.request_import_limit * 2
    # Not again straight away.
    feed_ids(user_client)
    assert len(importer["imports"]) == 2

    # Midnight: everything is back.
    shift(app, user_id, obsession_until=utcnow() - timedelta(seconds=1))
    data = user_client.get("/api/v1/feed").json()
    assert data["obsession"] is None
    assert other in [v["id"] for v in data["items"]]
    assert user_client.get(f"/api/v1/videos/{other}").status_code == 200
    assert user_client.get("/api/v1/recipes/feed").status_code == 200
    assert user_client.get("/api/v1/experiments").json()["obsession"] is None
    assert put(user_client, {"obsession_enabled": False}).status_code == 200


def test_no_more_fetching_with_plenty_unseen(
    app: FastAPI,
    admin_client: TestClient,
    user_client: TestClient,
    settings: Settings,
    importer: dict[str, Any],
) -> None:
    videos = [add_video(admin_client, settings, f"a{i}", 100 + i) for i in range(12)]
    user_id = me_id(user_client)
    set_experimental(admin_client, user_id, True)
    put(user_client, {"obsession_enabled": True})
    assert obsess(user_client, videos[0]).status_code == 200
    importer["status"] = "done"
    shift(app, user_id, obsession_fetched_at=utcnow() - timedelta(minutes=10))
    # 12 of theirs are still new to the user: no need for more yet.
    assert len(feed_ids(user_client)) == 10
    assert len(importer["imports"]) == 1


def test_a_single_video_still_loops(
    admin_client: TestClient, user_client: TestClient, settings: Settings
) -> None:
    # The importer isn't reachable here: the feed still works.
    video = add_video(admin_client, settings, "a1", 100)
    set_experimental(admin_client, me_id(user_client), True)
    put(user_client, {"obsession_enabled": True})
    assert obsess(user_client, video).status_code == 200
    assert feed_ids(user_client) == [video]
    assert feed_ids(user_client, [video, video, video]) == [video] * 10


def test_obsession_lasts_an_hour_or_until_midnight(
    admin_client: TestClient, user_client: TestClient, settings: Settings, app: FastAPI
) -> None:
    video = add_video(admin_client, settings, "a1", 100)
    user_id = me_id(user_client)
    set_experimental(admin_client, user_id, True)
    data = put(user_client, {"obsession_enabled": True}).json()
    assert data["obsession_hours"] == 1  # an hour unless changed
    before = utcnow()
    obsess(user_client, video)
    with app.state.sessionmaker() as db:
        row = db.get(ExperimentSettings, user_id)
        assert row is not None and row.obsession_until is not None
        assert timedelta(minutes=59) < row.obsession_until - before < timedelta(minutes=61)
    # Locked while it runs, then the whole day can be picked instead.
    assert put(user_client, {"obsession_hours": 0}).status_code == 409
    shift(app, user_id, obsession_until=utcnow() - timedelta(seconds=1))
    assert put(user_client, {"obsession_hours": 25}).status_code == 422
    assert put(user_client, {"obsession_hours": 0}).json()["obsession_hours"] == 0
    obsess(user_client, video)
    with app.state.sessionmaker() as db:
        row = db.get(ExperimentSettings, user_id)
        assert row is not None
        assert row.obsession_until == experiments.day_bounds(utcnow())[1]


def test_turning_experiments_off_ends_it(
    admin_client: TestClient, user_client: TestClient, settings: Settings
) -> None:
    video = add_video(admin_client, settings, "a1", 100)
    other = add_video(admin_client, settings, "b1", 100, creator="nagi")
    user_id = me_id(user_client)
    set_experimental(admin_client, user_id, True)
    put(user_client, {"obsession_enabled": True})
    obsess(user_client, video)
    assert user_client.get(f"/api/v1/videos/{other}").status_code == 423
    set_experimental(admin_client, user_id, False)
    assert user_client.get(f"/api/v1/videos/{other}").status_code == 200
    # And for good: turning them back on doesn't bring it back.
    set_experimental(admin_client, user_id, True)
    assert user_client.get(f"/api/v1/videos/{other}").status_code == 200


def test_an_admin_can_end_it(
    admin_client: TestClient, user_client: TestClient, settings: Settings
) -> None:
    video = add_video(admin_client, settings, "a1", 100)
    other = add_video(admin_client, settings, "b1", 100, creator="nagi")
    user_id = me_id(user_client)
    set_experimental(admin_client, user_id, True)
    put(user_client, {"obsession_enabled": True})
    obsess(user_client, video)
    listed = {u["id"]: u for u in admin_client.get("/api/v1/admin/users").json()}
    obsession = listed[user_id]["obsession"]
    assert obsession["creator_id"] == creator_of(user_client, video)
    assert obsession["name"] and obsession["until"]
    # Standard users can't, admins can.
    url = f"/api/v1/admin/users/{user_id}/obsession"
    assert user_client.delete(url, headers=csrf(user_client)).status_code == 403
    assert user_client.get(f"/api/v1/videos/{other}").status_code == 423
    response = admin_client.delete(url, headers=csrf(admin_client))
    assert response.status_code == 200 and response.json()["obsession"] is None
    assert user_client.get(f"/api/v1/videos/{other}").status_code == 200
    assert user_client.get("/api/v1/experiments").json()["obsession"] is None
    # Nothing to end is fine too.
    assert admin_client.delete(url, headers=csrf(admin_client)).status_code == 200
    missing = admin_client.delete("/api/v1/admin/users/9999/obsession", headers=csrf(admin_client))
    assert missing.status_code == 404


def creator_of(client: TestClient, video_id: int) -> int:
    return client.get(f"/api/v1/videos/{video_id}").json()["creator"]["id"]


def past(client: TestClient) -> list[tuple[str, int]]:
    response = client.get("/api/v1/experiments/obsessions")
    assert response.status_code == 200, response.text
    return [(p["name"], p["times"]) for p in response.json()]


def test_past_obsessions_are_counted_and_can_be_picked_again(
    app: FastAPI, admin_client: TestClient, user_client: TestClient, settings: Settings
) -> None:
    andy = add_video(admin_client, settings, "a1", 100)
    nagi = add_video(admin_client, settings, "b1", 900, creator="nagi")
    vimeo = add_video(admin_client, settings, "v1", 900, creator="vic", platform="vimeo")
    andy_id, nagi_id, vic_id = (creator_of(admin_client, v) for v in (andy, nagi, vimeo))
    user_id = me_id(user_client)
    assert past(user_client) == []
    set_experimental(admin_client, user_id, True)
    put(user_client, {"obsession_enabled": True})

    assert obsess(user_client, andy).status_code == 200
    shift(app, user_id, obsession_until=utcnow() - timedelta(seconds=1))
    assert obsess(user_client, nagi).status_code == 200
    shift(app, user_id, obsession_until=utcnow() - timedelta(seconds=1))
    # Picked again from the past ones, by creator.
    response = user_client.post(
        "/api/v1/experiments/obsession", json={"creator_id": andy_id}, headers=csrf(user_client)
    )
    assert response.status_code == 200, response.text
    assert response.json()["obsession"]["name"] == "@andy_cooks"
    # Most picked first, with a thumbnail of their most popular video.
    assert past(user_client) == [("@andy_cooks", 2), ("@nagi", 1)]
    first = user_client.get("/api/v1/experiments/obsessions").json()[0]
    assert first["creator_id"] == andy_id
    assert first["thumb_url"] == f"/media/thumbs/{andy}"
    # Only the user's own.
    assert past(admin_client) == []

    shift(app, user_id, obsession_until=utcnow() - timedelta(seconds=1))
    h = csrf(user_client)
    for body, code in (
        ({"creator_id": 999_999}, 404),
        ({}, 422),
        ({"video_id": andy, "creator_id": andy_id}, 422),
    ):
        response = user_client.post("/api/v1/experiments/obsession", json=body, headers=h)
        assert response.status_code == code, body
    # A creator on a source the user can't see can't be picked, and isn't listed.
    response = admin_client.put(
        f"/api/v1/admin/visibility/users/{user_id}",
        json={"mode": "only", "source_ids": [1]},
        headers=csrf(admin_client),
    )
    assert response.status_code == 200, response.text
    response = user_client.post(
        "/api/v1/experiments/obsession", json={"creator_id": vic_id}, headers=h
    )
    assert response.status_code == 404

    # Still listed (for the Taste screen) once experimental features are off.
    set_experimental(admin_client, user_id, False)
    assert past(user_client) == [("@andy_cooks", 2), ("@nagi", 1)]

    # Merging creators adds their counts up.
    response = admin_client.post(
        "/api/v1/admin/creators/merge",
        json={"target_id": nagi_id, "source_ids": [andy_id]},
        headers=csrf(admin_client),
    )
    assert response.status_code == 200, response.text
    assert past(user_client) == [("@nagi", 3)]


def test_a_running_obsession_counts_once_after_the_upgrade(tmp_path: Any) -> None:
    from alembic import command
    from alembic.config import Config
    from sqlalchemy import create_engine, text

    from app.db import MIGRATIONS_DIR

    url = f"sqlite:///{tmp_path / 'old.db'}"
    cfg = Config()
    cfg.set_main_option("script_location", str(MIGRATIONS_DIR))
    cfg.set_main_option("sqlalchemy.url", url)
    command.upgrade(cfg, "0016")
    engine = create_engine(url)
    with engine.begin() as conn:
        for name in ("joe", "sam"):
            conn.execute(
                text(
                    "INSERT INTO users (username, password_hash, role, is_active, created_at) "
                    "VALUES (:n, 'x', 'user', 1, '2026-12-01 00:00:00')"
                ),
                {"n": name},
            )
        # YouTube (source 1) is seeded by the migrations.
        conn.execute(
            text(
                "INSERT INTO creators (id, source_id, name, handle, is_hidden) "
                "VALUES (7, 1, 'Andy', 'andy', 0)"
            )
        )
        conn.execute(
            text(
                "INSERT INTO experiment_settings (user_id, obsession_enabled, "
                "obsession_creator_id, obsession_until, obsession_fetched_at, updated_at) VALUES "
                "(1, 1, 7, '2026-12-08 13:00:00', '2026-12-08 02:00:00', '2026-12-08 02:00:00'), "
                "(2, 0, NULL, NULL, NULL, '2026-12-08 02:00:00')"
            )
        )
    command.upgrade(cfg, "head")
    with engine.connect() as conn:
        rows = conn.execute(
            text("SELECT user_id, creator_id, times, last_at FROM obsession_counts")
        ).all()
    assert [tuple(r) for r in rows] == [(1, 7, 1, "2026-12-08 02:00:00")]
    engine.dispose()


def test_started_from_the_info_sheet_for_a_while(
    app: FastAPI, admin_client: TestClient, user_client: TestClient, settings: Settings
) -> None:
    first = add_video(admin_client, settings, "a1", 100)
    add_video(admin_client, settings, "a2", 200)
    add_video(admin_client, settings, "b1", 900, creator="nagi")
    # The video page says how many of the creator's videos the viewer can see.
    assert admin_client.get(f"/api/v1/videos/{first}").json()["creator"]["video_count"] == 2
    andy = creator_of(admin_client, first)
    user_id = me_id(user_client)

    def start(**body: Any) -> httpx.Response:
        return user_client.post(
            "/api/v1/experiments/obsession",
            json={"creator_id": andy, **body},
            headers=csrf(user_client),
        )

    assert start(hours=2).status_code == 403  # experimental features off
    set_experimental(admin_client, user_id, True)
    # Without a length it still needs obsession mode on; with one it doesn't.
    assert start().status_code == 400
    assert start(hours=25).status_code == 422
    response = start(hours=3)
    assert response.status_code == 200, response.text
    until = datetime.fromisoformat(response.json()["obsession"]["until"])
    assert abs((until - utcnow()) - timedelta(hours=3)) < timedelta(minutes=1)
    assert start(hours=1).status_code == 409  # already obsessed
    # Until midnight with 0.
    shift(app, user_id, obsession_until=utcnow() - timedelta(seconds=1))
    response = start(hours=0)
    assert response.status_code == 200, response.text
    until = datetime.fromisoformat(response.json()["obsession"]["until"])
    assert until == experiments.day_bounds(utcnow())[1]
    assert past(user_client) == [("@andy_cooks", 2)]
