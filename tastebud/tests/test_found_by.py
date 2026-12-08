"""Which importer job found a video (a watch, a followed creator, Fetch more, an import
or obsession mode): stored once, shown in the info sheet and the admin Videos tab."""

from __future__ import annotations

from collections.abc import Callable

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.models import Source
from tests.conftest import csrf
from tests.test_media import AUTH, video_body

URL = "https://www.youtube.com/@andy_cooks/shorts"


def _register(client: TestClient, external_id: str, found_by: dict | None) -> int:
    body = video_body(external_id, found_by=found_by)
    response = client.post("/internal/videos", json=body, headers=AUTH)
    assert response.status_code == 200, response.text
    return response.json()["id"]


def _allow_guests(admin_client: TestClient) -> None:
    response = admin_client.put(
        "/api/v1/admin/visibility/guest", json={"mode": "all"}, headers=csrf(admin_client)
    )
    assert response.status_code == 200, response.text


def test_found_by_is_kept_and_shown(
    app: FastAPI, admin_client: TestClient, new_client: Callable[[], TestClient]
) -> None:
    fetch = {"job_id": 12, "kind": "fetch", "label": URL, "by": "rita", "watch_id": None}
    video = _register(admin_client, "a1", fetch)
    shown = admin_client.get(f"/api/v1/videos/{video}").json()["found_by"]
    assert shown == {"kind": "fetch", "label": URL, "job_id": 12, "by": "rita"}

    # A later download by another job doesn't change who found it.
    watch = {"job_id": 40, "kind": "watch", "label": "@andy_cooks", "watch_id": 3}
    _register(admin_client, "a1", watch)
    assert admin_client.get(f"/api/v1/videos/{video}").json()["found_by"]["job_id"] == 12

    # The admin Videos tab has it too.
    rows = admin_client.get("/api/v1/admin/videos").json()["items"]
    assert rows[0]["found_by"]["kind"] == "fetch"

    # Guests don't see who asked.
    _allow_guests(admin_client)
    guest = new_client().get(f"/api/v1/videos/{video}").json()["found_by"]
    assert guest == {"kind": "fetch", "label": URL, "job_id": 12, "by": None}

    # With the source's links off, a URL label isn't shown.
    with app.state.sessionmaker() as db:
        for source in db.query(Source):
            source.show_links = False
        db.commit()
    assert admin_client.get(f"/api/v1/videos/{video}").json()["found_by"]["label"] is None


def test_unknown_kinds_and_none(admin_client: TestClient) -> None:
    odd = _register(admin_client, "b1", {"job_id": 1, "kind": "strange"})
    assert admin_client.get(f"/api/v1/videos/{odd}").json()["found_by"]["kind"] == "import"
    plain = _register(admin_client, "b2", None)
    assert admin_client.get(f"/api/v1/videos/{plain}").json()["found_by"] is None


def test_origins_fill_in_earlier_videos(admin_client: TestClient) -> None:
    old = _register(admin_client, "c1", None)
    known = _register(admin_client, "c2", {"job_id": 5, "kind": "follow", "label": "@x"})
    items = [
        {"platform": "youtube", "external_id": "c1", "job_id": 2, "kind": "watch", "label": "@a"},
        {"platform": "youtube", "external_id": "c2", "job_id": 3, "kind": "watch", "label": "@b"},
        {"platform": "youtube", "external_id": "gone", "job_id": 4, "kind": "watch"},
    ]
    response = admin_client.post("/internal/origins", json={"items": items}, headers=AUTH)
    assert response.status_code == 200, response.text
    assert response.json() == {"updated": 1}
    assert admin_client.get(f"/api/v1/videos/{old}").json()["found_by"]["label"] == "@a"
    assert admin_client.get(f"/api/v1/videos/{known}").json()["found_by"]["kind"] == "follow"
    # Importer token only.
    assert admin_client.post("/internal/origins", json={"items": []}).status_code == 401
