"""Creator profile pictures: registered by the importer, served with the source's visibility."""

from __future__ import annotations

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.config import Settings
from app.models import Creator
from tests.test_feed import add_video, set_guest, source_id
from tests.test_media import AUTH, video_body

AVATAR = "avatars/youtube/UCxyz.jpg"
JPEG = b"\xff\xd8avatar"


def _creator(app: FastAPI) -> Creator:
    with app.state.sessionmaker() as db:
        return db.scalars(select(Creator)).one()


def _write(settings: Settings, rel: str = AVATAR) -> None:
    path = settings.media_dir / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(JPEG)


def test_registration_stores_the_avatar_and_keeps_it(app: FastAPI, client: TestClient) -> None:
    body = video_body("v1")
    body["creator"]["avatar_path"] = AVATAR
    assert client.post("/internal/videos", json=body, headers=AUTH).status_code == 200
    assert _creator(app).avatar_path == AVATAR
    # A later video without one doesn't clear it.
    assert client.post("/internal/videos", json=video_body("v2"), headers=AUTH).status_code == 200
    assert _creator(app).avatar_path == AVATAR


def test_unsafe_avatar_path_rejected(client: TestClient) -> None:
    body = video_body("v1")
    body["creator"]["avatar_path"] = "../secrets/x.jpg"
    assert client.post("/internal/videos", json=body, headers=AUTH).status_code == 422


def test_avatar_for_an_existing_creator(app: FastAPI, client: TestClient) -> None:
    client.post("/internal/videos", json=video_body("v1"), headers=AUTH)
    creator = {"name": "Andy Cooks", "handle": "andy_cooks", "avatar_path": AVATAR}
    url = "/internal/creators/avatar"
    response = client.post(url, json={"platform": "youtube", "creator": creator}, headers=AUTH)
    assert response.json() == {"updated": True}
    assert _creator(app).avatar_path == AVATAR

    unknown = {**creator, "name": "Nobody", "handle": "nobody"}
    response = client.post(url, json={"platform": "youtube", "creator": unknown}, headers=AUTH)
    assert response.json() == {"updated": False}
    response = client.post(url, json={"platform": "tiktok", "creator": creator}, headers=AUTH)
    assert response.json() == {"updated": False}
    assert client.post(url, json={"platform": "youtube", "creator": creator}).status_code == 401
    no_path = {"name": "Andy Cooks"}
    response = client.post(url, json={"platform": "youtube", "creator": no_path}, headers=AUTH)
    assert response.status_code == 422


def test_avatar_served_with_source_visibility(
    app: FastAPI, admin_client: TestClient, settings: Settings
) -> None:
    vid = add_video(admin_client, settings, "v1", 10)
    creator = _creator(app)
    item = admin_client.get(f"/api/v1/videos/{vid}").json()
    assert item["creator"]["avatar_url"] is None
    assert admin_client.get(f"/media/avatars/{creator.id}").status_code == 404

    with app.state.sessionmaker() as db:
        db.get(Creator, creator.id).avatar_path = AVATAR
        db.commit()
    _write(settings)
    item = admin_client.get(f"/api/v1/videos/{vid}").json()
    assert item["creator"]["avatar_url"] == f"/media/avatars/{creator.id}"
    response = admin_client.get(f"/media/avatars/{creator.id}")
    assert response.status_code == 200
    assert response.content == JPEG
    assert response.headers["content-type"] == "image/jpeg"

    guest = TestClient(app)
    assert guest.get(f"/media/avatars/{creator.id}").status_code == 404  # guests see nothing yet
    set_guest(admin_client, "only", [source_id(app, "youtube")])
    assert guest.get(f"/media/avatars/{creator.id}").status_code == 200
    assert guest.get("/media/avatars/999").status_code == 404

    rows = admin_client.get("/api/v1/admin/creators").json()["items"]
    assert rows[0]["avatar_url"] == f"/media/avatars/{creator.id}"
