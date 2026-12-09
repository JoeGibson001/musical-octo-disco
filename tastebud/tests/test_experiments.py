"""Experimental features: an admin turns them on per account; timed mode blocks content
without a running timer and during the cooldown after one; the settings are the user's."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.config import Settings
from app.db import utcnow
from app.models import ExperimentSettings
from app.services import experiments
from tests.conftest import csrf
from tests.test_feed import add_video
from tests.test_recipes import add_recipe


def me_id(client: TestClient) -> int:
    return client.get("/api/v1/auth/me").json()["user"]["id"]


def set_experimental(admin_client: TestClient, user_id: int, on: bool) -> dict[str, Any]:
    response = admin_client.patch(
        f"/api/v1/admin/users/{user_id}", json={"experimental": on}, headers=csrf(admin_client)
    )
    assert response.status_code == 200, response.text
    return response.json()


def put(client: TestClient, body: dict[str, Any]) -> httpx.Response:
    return client.put("/api/v1/experiments", json=body, headers=csrf(client))


def start(client: TestClient, minutes: int) -> httpx.Response:
    return client.post("/api/v1/experiments/timer", json={"minutes": minutes}, headers=csrf(client))


def shift_timer(app: FastAPI, user_id: int, minutes: float) -> None:
    """Move the user's timer and cooldown back in time, as if minutes had passed."""
    with app.state.sessionmaker() as db:
        row = db.get(ExperimentSettings, user_id)
        assert row is not None
        delta = timedelta(minutes=minutes)
        if row.timer_ends_at:
            row.timer_ends_at -= delta
        if row.cooldown_ends_at:
            row.cooldown_ends_at -= delta
        db.commit()


def test_only_for_accounts_an_admin_turned_on(
    admin_client: TestClient, user_client: TestClient, new_client: Any
) -> None:
    assert user_client.get("/api/v1/experiments").status_code == 403
    assert put(user_client, {"timed_enabled": True}).status_code == 403
    assert new_client().get("/api/v1/experiments").status_code == 401

    user_id = me_id(user_client)
    assert set_experimental(admin_client, user_id, True)["experimental"] is True
    assert user_client.get("/api/v1/auth/me").json()["user"]["experimental"] is True
    data = user_client.get("/api/v1/experiments").json()
    assert data["timed_enabled"] is False
    assert data["state"] == "off"
    assert data["timer_max_minutes"] == 30
    assert data["cooldown_minutes"] == 60
    assert data["shrink_enabled"] is False

    # A standard user can't turn it on for themselves.
    response = user_client.patch(
        f"/api/v1/admin/users/{user_id}", json={"experimental": True}, headers=csrf(user_client)
    )
    assert response.status_code == 403


def test_timed_mode_blocks_content_until_a_timer_runs(
    app: FastAPI, admin_client: TestClient, user_client: TestClient, settings: Settings
) -> None:
    video = add_video(admin_client, settings, "v1", 1000)
    user_id = me_id(user_client)
    set_experimental(admin_client, user_id, True)
    assert user_client.get("/api/v1/feed").status_code == 200

    data = put(
        user_client, {"timed_enabled": True, "timer_max_minutes": 20, "cooldown_minutes": 45}
    ).json()
    assert data["state"] == "needs_timer"
    assert data["locked"] is False

    for path in (
        "/api/v1/feed",
        f"/api/v1/videos/{video}",
        f"/media/videos/{video}",
        f"/media/thumbs/{video}",
    ):
        response = user_client.get(path)
        assert response.status_code == 423, path
        assert response.json()["detail"] == {"code": "timed", "state": "needs_timer", "until": None}
    assert user_client.get("/api/v1/recipes/feed").status_code == 423
    # Other people aren't affected.
    assert admin_client.get("/api/v1/feed").status_code == 200

    # No longer than the user's own longest timer.
    assert start(user_client, 21).status_code == 400
    data = start(user_client, 20).json()
    assert data["state"] == "running"
    assert data["locked"] is True
    assert user_client.get("/api/v1/feed").status_code == 200
    assert user_client.get(f"/media/videos/{video}").status_code == 200

    # Locked while it runs: can't be turned off or changed, nor a second timer started.
    assert put(user_client, {"timed_enabled": False}).status_code == 409
    assert put(user_client, {"cooldown_minutes": 0}).status_code == 409
    assert start(user_client, 5).status_code == 409
    # Shrinking settings can still change, and unchanged timed values are fine.
    response = put(
        user_client, {"shrink_enabled": True, "shrink_rate": 2.5, "timer_max_minutes": 20}
    )
    assert response.status_code == 200, response.text
    assert response.json()["shrink_rate"] == 2.5

    # Time's up: the cooldown blocks everything.
    shift_timer(app, user_id, 21)
    response = user_client.get("/api/v1/feed")
    assert response.status_code == 423
    detail = response.json()["detail"]
    assert detail["state"] == "cooldown"
    assert detail["until"] is not None
    assert user_client.get(f"/media/thumbs/{video}").status_code == 423
    assert start(user_client, 5).status_code == 409
    assert put(user_client, {"timed_enabled": False}).status_code == 409
    assert user_client.get("/api/v1/experiments").json()["state"] == "cooldown"

    # Cooldown over: a new timer is needed.
    shift_timer(app, user_id, 45)
    data = user_client.get("/api/v1/experiments").json()
    assert data["state"] == "needs_timer"
    assert data["locked"] is False
    assert user_client.get("/api/v1/feed").status_code == 423
    assert start(user_client, 10).status_code == 200
    assert user_client.get("/api/v1/feed").status_code == 200


def test_turning_it_off(app: FastAPI, admin_client: TestClient, user_client: TestClient) -> None:
    user_id = me_id(user_client)
    set_experimental(admin_client, user_id, True)
    put(user_client, {"timed_enabled": True})
    assert user_client.get("/api/v1/feed").status_code == 423

    # Off again (allowed before a timer starts): content loads, the old timer is forgotten.
    data = put(user_client, {"timed_enabled": False}).json()
    assert data["state"] == "off"
    assert user_client.get("/api/v1/feed").status_code == 200

    # An admin turning experimental features off lifts the block, even mid-cooldown.
    put(user_client, {"timed_enabled": True, "cooldown_minutes": 30})
    assert start(user_client, 1).status_code == 200
    shift_timer(app, user_id, 2)
    assert user_client.get("/api/v1/feed").status_code == 423
    set_experimental(admin_client, user_id, False)
    assert user_client.get("/api/v1/feed").status_code == 200
    assert user_client.get("/api/v1/experiments").status_code == 403


def test_no_cooldown_goes_straight_back_to_needing_a_timer(
    app: FastAPI, admin_client: TestClient, user_client: TestClient
) -> None:
    user_id = me_id(user_client)
    set_experimental(admin_client, user_id, True)
    put(user_client, {"timed_enabled": True, "cooldown_minutes": 0})
    start(user_client, 5)
    shift_timer(app, user_id, 6)
    assert user_client.get("/api/v1/experiments").json()["state"] == "needs_timer"
    assert start(user_client, 5).status_code == 200


def test_settings_are_checked(admin_client: TestClient, user_client: TestClient) -> None:
    set_experimental(admin_client, me_id(user_client), True)
    for body in (
        {"timer_max_minutes": 0},
        {"timer_max_minutes": 241},
        {"cooldown_minutes": -1},
        {"cooldown_minutes": 1441},
        {"shrink_rate": 0},
        {"shrink_rate": 101},
        {"shrink_restore_minutes": 0},
        {"shrink_restore_minutes": 121},
    ):
        assert put(user_client, body).status_code == 422, body
    data = put(
        user_client,
        {
            "shrink_enabled": True,
            "shrink_rate": 0.5,
            "shrink_restore_minutes": 20,
            "timer_max_minutes": 240,
        },
    ).json()
    assert data["shrink_enabled"] is True
    assert data["shrink_rate"] == 0.5
    assert data["shrink_restore_minutes"] == 20
    assert data["timer_max_minutes"] == 240
    # Nothing is blocked by shrinking.
    assert user_client.get("/api/v1/feed").status_code == 200
    # Starting a timer needs timed mode on.
    assert start(user_client, 5).status_code == 400


def test_timer_state_uses_utc(
    app: FastAPI, admin_client: TestClient, user_client: TestClient
) -> None:
    set_experimental(admin_client, me_id(user_client), True)
    put(user_client, {"timed_enabled": True})
    before = utcnow()
    data = start(user_client, 15).json()
    assert data["until"].endswith(("Z", "+00:00"))
    assert data["now"].endswith(("Z", "+00:00"))
    assert abs((before + timedelta(minutes=15)).timestamp() - _ts(data["until"])) < 5


def _ts(iso: str) -> float:
    return datetime.fromisoformat(iso.replace("Z", "+00:00")).timestamp()


def view(client: TestClient, video_id: int) -> None:
    response = client.post(
        f"/api/v1/videos/{video_id}/view",
        json={"watched_s": 5, "completed": False},
        headers=csrf(client),
    )
    assert response.status_code == 200, response.text


def test_daily_allowance(
    admin_client: TestClient, user_client: TestClient, settings: Settings
) -> None:
    videos = [add_video(admin_client, settings, f"v{i}", 1000 + i) for i in range(8)]
    recipe = add_recipe(admin_client, settings, "pie")
    set_experimental(admin_client, me_id(user_client), True)
    data = put(user_client, {"allowance_enabled": True, "allowance_daily": 5}).json()
    assert data["allowance_used"] == 0
    assert data["allowance_locked"] is False

    # A page holds no more than what's left.
    page = user_client.get("/api/v1/feed").json()["items"]
    assert len(page) == 5
    # The app already has those 5 (unwatched): nothing more today.
    have = ",".join(str(v["id"]) for v in page)
    response = user_client.get(f"/api/v1/feed?exclude={have}")
    assert response.status_code == 423
    detail = response.json()["detail"]
    assert detail["code"] == "allowance"
    assert detail["daily"] == 5
    assert detail["used"] == 0

    # Watching two of them uses two.
    view(user_client, page[0]["id"])
    view(user_client, page[1]["id"])
    view(user_client, page[1]["id"])  # watching again doesn't count twice
    assert user_client.get("/api/v1/experiments").json()["allowance_used"] == 2
    assert user_client.get(f"/api/v1/feed?exclude={have}").status_code == 423
    # Without the loaded ones, there's room for 3.
    seen = f"{page[0]['id']},{page[1]['id']}"
    assert len(user_client.get(f"/api/v1/feed?exclude={seen}").json()["items"]) == 3

    for item in page[2:]:
        view(user_client, item["id"])
    data = user_client.get("/api/v1/experiments").json()
    assert data["allowance_used"] == 5
    assert data["allowance_locked"] is True
    assert user_client.get("/api/v1/feed").status_code == 423
    assert user_client.get("/api/v1/recipes/feed").status_code == 423
    # Locked once used up: can't be raised or turned off today.
    assert put(user_client, {"allowance_daily": 50}).status_code == 409
    assert put(user_client, {"allowance_enabled": False}).status_code == 409
    # Other settings still change; collections and history stay open.
    assert put(user_client, {"fade_enabled": True}).status_code == 200
    assert user_client.get("/api/v1/feed?filter=history").status_code == 200
    assert user_client.get(f"/api/v1/videos/{videos[7]}").status_code == 200
    assert user_client.get(f"/api/v1/recipes/{recipe}").status_code == 200
    # Nobody else is affected.
    assert admin_client.get("/api/v1/feed").status_code == 200


def test_recipes_count_towards_the_allowance(
    admin_client: TestClient, user_client: TestClient, settings: Settings
) -> None:
    recipes = [add_recipe(admin_client, settings, f"pie-{i}") for i in range(6)]
    set_experimental(admin_client, me_id(user_client), True)
    put(user_client, {"allowance_enabled": True, "allowance_daily": 5})
    assert len(user_client.get("/api/v1/recipes/feed").json()["items"]) == 5
    for recipe in recipes[:5]:
        response = user_client.put(
            f"/api/v1/recipes/{recipe}/verdict", json={"value": "like"}, headers=csrf(user_client)
        )
        assert response.status_code == 200, response.text
    assert user_client.get("/api/v1/recipes/feed").status_code == 423
    assert user_client.get("/api/v1/experiments").json()["allowance_used"] == 5


def test_day_starts_at_midnight_in_sydney() -> None:
    # 14:00 UTC on 7 Dec is 1 am on 8 Dec in Sydney (summer time, UTC+11).
    now = datetime(2026, 12, 7, 14, 0, tzinfo=UTC)
    start, end = experiments.day_bounds(now)
    assert start == datetime(2026, 12, 7, 13, 0, tzinfo=UTC)
    assert end == datetime(2026, 12, 8, 13, 0, tzinfo=UTC)


def test_cook_one_adds_to_a_to_cook_collection(
    admin_client: TestClient, user_client: TestClient, settings: Settings
) -> None:
    video = add_video(admin_client, settings, "v1", 1000)
    recipe = add_recipe(admin_client, settings, "pie")

    def cook(kind: str, item_id: int) -> httpx.Response:
        return user_client.post(
            "/api/v1/experiments/cook",
            json={"kind": kind, "id": item_id},
            headers=csrf(user_client),
        )

    assert cook("video", video).status_code == 403
    set_experimental(admin_client, me_id(user_client), True)
    first = cook("video", video)
    assert first.status_code == 200, first.text
    assert first.json()["name"] == "To cook"
    second = cook("recipe", recipe)
    assert second.json()["collection_id"] == first.json()["collection_id"]
    assert cook("recipe", 999_999).status_code == 404

    collection = first.json()["collection_id"]
    names = {c["name"]: c for c in user_client.get("/api/v1/collections").json()}
    assert names["To cook"]["id"] == collection
    feed = user_client.get(f"/api/v1/feed?filter=collection:{collection}").json()
    assert [v["id"] for v in feed["items"]] == [video]
    recipes = user_client.get(f"/api/v1/recipes/feed?filter=collection:{collection}").json()
    assert [r["id"] for r in recipes["items"]] == [recipe]


def test_new_settings_are_checked(admin_client: TestClient, user_client: TestClient) -> None:
    set_experimental(admin_client, me_id(user_client), True)
    for body in (
        {"fade_rate": 0},
        {"fade_restore_minutes": 121},
        {"cook_every": 1},
        {"allowance_daily": 4},
        {"friction_after": 0},
        {"friction_step": 3.5},
    ):
        assert put(user_client, body).status_code == 422, body
    data = put(
        user_client,
        {
            "fade_enabled": True,
            "fade_rate": 5,
            "cook_enabled": True,
            "cook_every": 3,
            "friction_enabled": True,
            "friction_after": 10,
            "friction_step": 1.5,
        },
    ).json()
    assert (data["fade_rate"], data["cook_every"], data["friction_after"]) == (5, 3, 10)
    assert data["friction_step"] == 1.5
    assert data["limits"]["cook_every"] == [2, 20]
    assert data["allowance_used"] is None  # the allowance is off


def test_fast_scroll_settings(admin_client: TestClient, user_client: TestClient) -> None:
    set_experimental(admin_client, me_id(user_client), True)
    data = user_client.get("/api/v1/experiments").json()
    assert (data["fast_enabled"], data["fast_seconds"]) == (False, 1)
    for body in ({"fast_seconds": 0}, {"fast_seconds": 3}):
        assert put(user_client, body).status_code == 422, body
    data = put(user_client, {"fast_enabled": True, "fast_seconds": 2}).json()
    assert (data["fast_enabled"], data["fast_seconds"]) == (True, 2)
    assert data["limits"]["fast_seconds"] == [1, 2]
    assert data["fast_glide"] is False
    assert put(user_client, {"fast_glide": True}).json()["fast_glide"] is True
