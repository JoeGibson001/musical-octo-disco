"""Moods show a cover and counts like collections, and can be exclusionary
("everything except these creators and tags")."""

from __future__ import annotations

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.config import Settings
from app.models import Creator, Tag
from tests.conftest import csrf
from tests.test_feed import add_video, ids
from tests.test_library import entity_id


def _feed(client: TestClient, mood_id: int) -> list[int]:
    return ids(client.get("/api/v1/feed", params={"filter": f"mood:{mood_id}"}))


def test_exclusionary_moods(
    app: FastAPI, admin_client: TestClient, user_client: TestClient, settings: Settings
) -> None:
    curry = add_video(admin_client, settings, "curry", 50, tags=["curry"], creator="someone")
    andy = add_video(admin_client, settings, "andy", 30, tags=["salad"], creator="andy_cooks")
    salad = add_video(admin_client, settings, "salad", 99, tags=["salad"], creator="someone")
    tag_curry = entity_id(app, Tag, "curry")
    creator_andy = entity_id(app, Creator, "andy_cooks")
    h = csrf(user_client)
    made = user_client.post(
        "/api/v1/moods",
        json={
            "name": "No curry",
            "mode": "exclude",
            "rules": [
                {"entity_type": "tag", "entity_id": tag_curry},
                {"entity_type": "creator", "entity_id": creator_andy},
            ],
        },
        headers=h,
    )
    assert made.status_code == 201, made.text
    mood = made.json()
    assert (mood["mode"], mood["count"], mood["recipe_count"]) == ("exclude", 1, 0)
    assert mood["cover_url"] == f"/media/thumbs/{salad}"
    assert _feed(user_client, mood["id"]) == [salad]

    # Back to an ordinary mood: only those.
    changed = user_client.patch(f"/api/v1/moods/{mood['id']}", json={"mode": "include"}, headers=h)
    assert changed.json()["count"] == 2
    assert changed.json()["cover_url"] == f"/media/thumbs/{curry}"  # the most popular
    assert sorted(_feed(user_client, mood["id"])) == sorted([curry, andy])

    # An exclusionary mood with no rules holds everything; an ordinary one nothing.
    empty = user_client.post(
        "/api/v1/moods", json={"name": "All", "mode": "exclude"}, headers=h
    ).json()
    assert empty["count"] == 3
    nothing = user_client.post("/api/v1/moods", json={"name": "None"}, headers=h).json()
    assert (nothing["count"], nothing["cover_url"]) == (0, None)
    bad = user_client.post("/api/v1/moods", json={"name": "X", "mode": "odd"}, headers=h)
    assert bad.status_code == 422


def test_hidden_and_invisible_videos_are_not_counted(
    app: FastAPI, admin_client: TestClient, user_client: TestClient, settings: Settings
) -> None:
    add_video(admin_client, settings, "a", 50, tags=["curry"], creator="someone")
    add_video(admin_client, settings, "b", 40, tags=["curry"], creator="andy_cooks")
    h = csrf(user_client)
    rules = [{"entity_type": "tag", "entity_id": entity_id(app, Tag, "curry")}]
    mood = user_client.post("/api/v1/moods", json={"name": "Curry", "rules": rules}, headers=h)
    assert mood.json()["count"] == 2
    creator = entity_id(app, Creator, "andy_cooks")
    assert user_client.put(f"/api/v1/hidden/creator/{creator}", headers=h).status_code in (200, 204)
    listed = user_client.get("/api/v1/moods").json()
    assert listed[0]["count"] == 1
