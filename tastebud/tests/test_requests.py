"""Requests (fetch more of a creator or tag), source editing, and the Favourites heart."""

from __future__ import annotations

import json
from collections.abc import Callable

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.config import Settings
from app.models import Creator, Tag
from app.services.importer_client import ImporterClient
from tests.conftest import USER_PASSWORD, create_user, csrf, login
from tests.test_feed import add_video, source_id


@pytest.fixture
def sent(app: FastAPI) -> list[dict]:
    """Bodies of the import requests sent to a fake importer."""
    bodies: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        bodies.append(body)
        return httpx.Response(202, json={"id": 9, "status": "queued", "url": body["url"]})

    app.state.importer = ImporterClient("http://i", "t", transport=httpx.MockTransport(handler))
    return bodies


@pytest.fixture
def requester(admin_client: TestClient, new_client: Callable[[], TestClient]) -> TestClient:
    create_user(admin_client, "rita", role="requester")
    c = new_client()
    assert login(c, "rita", USER_PASSWORD).status_code == 200
    return c


def entity_ids(app: FastAPI) -> tuple[int, int]:
    with app.state.sessionmaker() as db:
        creator = db.scalar(select(Creator.id).where(Creator.handle == "andy_cooks"))
        tag = db.scalar(select(Tag.id).where(Tag.name == "pasta"))
    return creator, tag


def test_fetch_more_of_a_creator_and_a_tag(
    app: FastAPI, admin_client: TestClient, requester: TestClient, settings: Settings, sent
) -> None:
    add_video(admin_client, settings, "v1", 100)
    creator, tag = entity_ids(app)
    youtube = source_id(app, "youtube")
    h = csrf(requester)

    response = requester.post(
        "/api/v1/requests/fetch", json={"kind": "creator", "id": creator}, headers=h
    )
    assert response.status_code == 202, response.text
    assert response.json()["label"] == "@andy_cooks on YouTube"
    fetch = {"limit": 30, "origin": "fetch", "requested_by": "rita"}
    assert sent[-1] == {"url": "https://www.youtube.com/@andy_cooks/shorts", **fetch}

    body = {"kind": "tag", "id": tag, "source_id": youtube}
    assert requester.post("/api/v1/requests/fetch", json=body, headers=h).status_code == 202
    assert sent[-1] == {"url": "https://www.youtube.com/hashtag/pasta/shorts", **fetch}

    # A tag needs a source; unknown ids are 404.
    no_source = requester.post("/api/v1/requests/fetch", json={"kind": "tag", "id": tag}, headers=h)
    assert no_source.status_code == 400
    missing = requester.post(
        "/api/v1/requests/fetch", json={"kind": "creator", "id": 999}, headers=h
    )
    assert missing.status_code == 404
    assert len(sent) == 2


def test_fetch_needs_a_suffix_and_a_visible_source(
    app: FastAPI, admin_client: TestClient, requester: TestClient, settings: Settings, sent
) -> None:
    add_video(admin_client, settings, "v1", 100)
    creator, _ = entity_ids(app)
    youtube = source_id(app, "youtube")
    ha = csrf(admin_client)
    admin_client.patch(
        f"/api/v1/admin/sources/{youtube}", json={"creator_url_suffix": ""}, headers=ha
    )
    response = requester.post(
        "/api/v1/requests/fetch", json={"kind": "creator", "id": creator}, headers=csrf(requester)
    )
    assert response.status_code == 400
    assert "no creator URL suffix" in response.json()["detail"]

    admin_client.patch(
        f"/api/v1/admin/sources/{youtube}", json={"creator_url_suffix": "/@{name}"}, headers=ha
    )
    users = admin_client.get("/api/v1/admin/users").json()
    rita = next(u for u in users if u["username"] == "rita")
    admin_client.put(
        f"/api/v1/admin/visibility/users/{rita['id']}",
        json={"mode": "only", "source_ids": []},
        headers=ha,
    )
    hidden = requester.post(
        "/api/v1/requests/fetch", json={"kind": "creator", "id": creator}, headers=csrf(requester)
    )
    assert hidden.status_code == 400
    assert requester.get("/api/v1/requests/sources").json() == []
    assert sent == []
    # Admins aren't limited by their own visibility here.
    ok = admin_client.post(
        "/api/v1/requests/fetch", json={"kind": "creator", "id": creator}, headers=ha
    )
    assert ok.status_code == 202
    assert sent[-1]["url"] == "https://www.youtube.com/@andy_cooks"


def test_edit_and_add_sources(app: FastAPI, admin_client: TestClient) -> None:
    h = csrf(admin_client)
    youtube = source_id(app, "youtube")
    url = f"/api/v1/admin/sources/{youtube}"
    changed = admin_client.patch(
        url,
        json={"name": "YT", "base_url": "https://m.youtube.com/", "tag_url_suffix": "/t/{name}"},
        headers=h,
    )
    assert changed.status_code == 200, changed.text
    out = changed.json()
    assert (out["name"], out["base_url"], out["tag_url_suffix"]) == (
        "YT",
        "https://m.youtube.com",
        "/t/{name}",
    )
    assert out["creator_url_suffix"] == "/@{name}/shorts"  # untouched
    for bad in (
        {"tag_url_suffix": "no-slash/{name}"},
        {"tag_url_suffix": "/no-name"},
        {"base_url": "ftp://x"},
    ):
        assert admin_client.patch(url, json=bad, headers=h).status_code == 422

    made = admin_client.post(
        "/api/v1/admin/sources",
        json={
            "name": "Vimeo",
            "platform": "vimeo",
            "base_url": "https://vimeo.com",
            "creator_url_suffix": "/{name}/videos",
        },
        headers=h,
    )
    assert made.status_code == 201, made.text
    assert made.json()["tag_url_suffix"] == ""
    again = admin_client.post(
        "/api/v1/admin/sources",
        json={"name": "vimeo", "platform": "vimeo2", "base_url": "https://vimeo.com"},
        headers=h,
    )
    assert again.status_code == 409
    taken = admin_client.patch(url, json={"name": "Vimeo"}, headers=h)
    assert taken.status_code == 409


def test_favourite_heart(
    admin_client: TestClient, user_client: TestClient, settings: Settings
) -> None:
    video = add_video(admin_client, settings, "v1", 100)
    h = csrf(user_client)
    assert user_client.get(f"/api/v1/videos/{video}").json()["favourite"] is False
    on = user_client.put(f"/api/v1/videos/{video}/favourite", headers=h)
    assert on.json() == {"video_id": video, "favourite": True}
    assert user_client.put(f"/api/v1/videos/{video}/favourite", headers=h).status_code == 200
    assert user_client.get(f"/api/v1/videos/{video}").json()["favourite"] is True
    feed = user_client.get("/api/v1/feed").json()["items"]
    assert feed[0]["favourite"] is True
    collections = user_client.get("/api/v1/collections").json()
    favourites = next(c for c in collections if c["kind"] == "favourites")
    items = user_client.get(f"/api/v1/feed?filter=collection:{favourites['id']}").json()["items"]
    assert [i["id"] for i in items] == [video]
    # Only the viewer's own Favourites.
    assert admin_client.get(f"/api/v1/videos/{video}").json()["favourite"] is False

    off = user_client.delete(f"/api/v1/videos/{video}/favourite", headers=h)
    assert off.json()["favourite"] is False
    assert user_client.get(f"/api/v1/videos/{video}").json()["favourite"] is False
    assert TestClient(user_client.app).put(f"/api/v1/videos/{video}/favourite").status_code == 401
    assert user_client.put("/api/v1/videos/999/favourite", headers=h).status_code == 404
