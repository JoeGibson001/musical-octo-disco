"""The videos switch per viewer (off = recipes only), for guests, each user and the
default new users start with."""

from __future__ import annotations

from collections.abc import Callable

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.config import Settings
from tests.conftest import USER_PASSWORD, create_user, csrf, login
from tests.test_feed import add_video, ids, set_guest, source_id
from tests.test_recipes import add_recipe, recipe_source_id


def put_access(client: TestClient, path: str, **body: object) -> dict:
    response = client.put(f"/api/v1/admin/visibility/{path}", json=body, headers=csrf(client))
    assert response.status_code == 200, response.text
    return response.json()


def test_videos_off_for_a_user_means_recipes_only(
    app: FastAPI, admin_client: TestClient, user_client: TestClient, settings: Settings
) -> None:
    video = add_video(admin_client, settings, "v1", 1000)
    recipe = add_recipe(admin_client, settings, "pie")
    alice = user_client.get("/api/v1/auth/me").json()
    assert alice["videos"] is True
    assert ids(user_client.get("/api/v1/feed")) == [video]

    saved = put_access(admin_client, f"users/{alice['user']['id']}", mode="all", videos=False)
    assert saved["videos"] is False
    assert user_client.get("/api/v1/auth/me").json()["videos"] is False
    assert ids(user_client.get("/api/v1/feed")) == []
    assert user_client.get(f"/api/v1/videos/{video}").status_code == 404
    assert user_client.get(f"/media/videos/{video}").status_code == 404
    assert user_client.get(f"/media/thumbs/{video}").status_code == 404
    assert ids(user_client.get("/api/v1/recipes/feed")) == [recipe]
    # Others are untouched, and turning it back on brings the videos back.
    assert ids(admin_client.get("/api/v1/feed")) == [video]
    put_access(admin_client, f"users/{alice['user']['id']}", mode="all", videos=True)
    assert ids(user_client.get("/api/v1/feed")) == [video]


def test_videos_off_for_guests(
    app: FastAPI, admin_client: TestClient, client: TestClient, settings: Settings
) -> None:
    video = add_video(admin_client, settings, "v1", 1000)
    recipe = add_recipe(admin_client, settings, "pie")
    allowed = [source_id(app, "youtube"), recipe_source_id(app)]
    set_guest(admin_client, "only", allowed)
    guest = TestClient(app)
    assert guest.get("/api/v1/auth/me").json()["videos"] is True
    assert ids(guest.get("/api/v1/feed")) == [video]

    put_access(admin_client, "guest", mode="only", source_ids=allowed, videos=False)
    assert guest.get("/api/v1/auth/me").json()["videos"] is False
    assert ids(guest.get("/api/v1/feed")) == []
    assert guest.get(f"/media/videos/{video}").status_code == 404
    assert ids(guest.get("/api/v1/recipes/feed")) == [recipe]


def test_new_users_start_with_the_default(
    app: FastAPI,
    admin_client: TestClient,
    user_client: TestClient,
    new_client: Callable[[], TestClient],
    settings: Settings,
) -> None:
    add_video(admin_client, settings, "v1", 1000)
    add_recipe(admin_client, settings, "pie")
    recipes_source = recipe_source_id(app)
    saved = put_access(
        admin_client, "new-users", mode="only", source_ids=[recipes_source], videos=False
    )
    assert (saved["subject"], saved["videos"], saved["source_ids"]) == (
        "new_users",
        False,
        [recipes_source],
    )
    rows = admin_client.get("/api/v1/admin/visibility").json()
    assert rows[1]["subject"] == "new_users" and rows[1]["videos"] is False

    create_user(admin_client, "bob")
    bob = new_client()
    assert login(bob, "bob", USER_PASSWORD).status_code == 200
    assert bob.get("/api/v1/auth/me").json()["videos"] is False
    assert ids(bob.get("/api/v1/feed")) == []
    row = next(
        r for r in admin_client.get("/api/v1/admin/visibility").json() if r["username"] == "bob"
    )
    assert (row["mode"], row["source_ids"], row["videos"]) == ("only", [recipes_source], False)
    # Existing users keep theirs.
    assert user_client.get("/api/v1/auth/me").json()["videos"] is True

    # Only admins set it.
    denied = user_client.put(
        "/api/v1/admin/visibility/new-users",
        json={"mode": "all", "videos": True},
        headers=csrf(user_client),
    )
    assert denied.status_code == 403
