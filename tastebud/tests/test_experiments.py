"""Experimental features: an admin turns them on per account; timed mode blocks content
without a running timer and during the cooldown after one; the settings are the user's."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

import httpx
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.config import Settings
from app.db import utcnow
from app.models import ExperimentSettings
from tests.conftest import csrf
from tests.test_feed import add_video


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
        {"shrink_rate": 11},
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
