"""Per-source "link to the site" switch: off means nothing links back to the source."""

from __future__ import annotations

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.config import Settings
from app.models import Creator, Source
from app.services.sources import link_hosts
from tests.conftest import csrf
from tests.test_feed import add_video, source_id

CREATOR_URL = "https://www.youtube.com/@andy_cooks"


def _with_creator_url(app: FastAPI) -> None:
    with app.state.sessionmaker() as db:
        db.scalars(select(Creator)).one().url = CREATOR_URL
        db.commit()


def _set_links(admin_client: TestClient, sid: int, on: bool) -> dict:
    response = admin_client.patch(
        f"/api/v1/admin/sources/{sid}", json={"show_links": on}, headers=csrf(admin_client)
    )
    assert response.status_code == 200, response.text
    return response.json()


def test_links_on_by_default(app: FastAPI, admin_client: TestClient, settings: Settings) -> None:
    vid = add_video(admin_client, settings, "v1", 10)
    _with_creator_url(app)
    item = admin_client.get(f"/api/v1/videos/{vid}").json()
    assert item["original_url"].startswith("https://www.youtube.com/")
    assert item["creator"]["url"] == CREATOR_URL
    assert item["source"]["links"] is True
    assert item["source"]["link_hosts"] == []
    listed = admin_client.get("/api/v1/admin/sources").json()
    assert next(s for s in listed if s["platform"] == "youtube")["show_links"] is True


def test_links_off_hides_every_source_url(
    app: FastAPI, admin_client: TestClient, settings: Settings
) -> None:
    vid = add_video(admin_client, settings, "v1", 10)
    _with_creator_url(app)
    sid = source_id(app, "youtube")
    assert _set_links(admin_client, sid, False)["show_links"] is False

    item = admin_client.get(f"/api/v1/videos/{vid}").json()
    assert item["original_url"] is None
    assert item["creator"]["url"] is None
    assert item["source"]["links"] is False
    assert item["source"]["link_hosts"] == ["youtube.com", "youtu.be"]
    feed = admin_client.get("/api/v1/feed").json()["items"]
    assert feed and all(v["original_url"] is None for v in feed)

    assert _set_links(admin_client, sid, True)["show_links"] is True
    item = admin_client.get(f"/api/v1/videos/{vid}").json()
    assert item["original_url"].startswith("https://www.youtube.com/")


def test_link_hosts_strip_www() -> None:
    source = Source(name="Example", platform="example", base_url="https://www.example.com")
    source.show_links = True
    assert link_hosts(source) == []
    source.show_links = False
    assert link_hosts(source) == ["example.com"]


def test_new_source_can_start_without_links(admin_client: TestClient) -> None:
    body = {
        "name": "Example",
        "platform": "example",
        "base_url": "https://example.com",
        "show_links": False,
    }
    response = admin_client.post("/api/v1/admin/sources", json=body, headers=csrf(admin_client))
    assert response.status_code == 201, response.text
    assert response.json()["show_links"] is False
