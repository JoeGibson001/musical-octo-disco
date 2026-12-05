"""Internal API: registering videos and metrics. Sources and watch URL building."""

from __future__ import annotations

from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.models import Creator, Source, Tag, Video, VideoMetrics
from app.services.sources import SourceError, build_watch_url
from tests.conftest import INTERNAL_TOKEN, csrf

AUTH = {"Authorization": f"Bearer {INTERNAL_TOKEN}"}


def video_body(external_id: str = "abc123", **overrides: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "platform": "youtube",
        "external_id": external_id,
        "title": "Carbonara #pasta",
        "description": "Recipe:\n200g pasta\nhttps://example.com",
        "original_url": f"https://www.youtube.com/shorts/{external_id}",
        "creator": {
            "name": "Andy Cooks",
            "handle": "@andy_cooks",
            "external_id": "UCxyz",
            "url": "https://www.youtube.com/@andy_cooks",
            "follower_count": 6390000,
        },
        "tags": ["Pasta", "#Italian", " comfort   food ", "pasta"],
        "duration_s": 61.5,
        "width": 1080,
        "height": 1920,
        "file_path": f"videos/youtube/{external_id}.mp4",
        "thumb_path": f"thumbs/youtube/{external_id}.jpg",
        "metadata_path": f"metadata/youtube/{external_id}.json",
        "published_at": "2026-12-04T05:01:20+00:00",
        "metrics": {"view_count": 1000, "like_count": 50, "fetched_at": "2026-12-05T00:00:00Z"},
    }
    body.update(overrides)
    return body


def _db(app: FastAPI):
    return app.state.sessionmaker()


def test_youtube_source_is_seeded(app: FastAPI, client: TestClient) -> None:
    with _db(app) as db:
        yt = db.scalar(select(Source).where(Source.platform == "youtube"))
    assert yt is not None
    assert yt.base_url == "https://www.youtube.com"
    assert yt.creator_url_suffix == "/@{name}/shorts"
    assert yt.tag_url_suffix == "/hashtag/{name}/shorts"


def test_register_video(app: FastAPI, client: TestClient) -> None:
    response = client.post("/internal/videos", json=video_body(), headers=AUTH)
    assert response.status_code == 200, response.text
    assert response.json()["created"] is True
    with _db(app) as db:
        video = db.scalars(select(Video)).one()
        assert video.source.platform == "youtube"
        assert video.creator is not None
        assert video.creator.handle == "andy_cooks"
        assert sorted(t.name for t in video.tags) == ["comfort food", "italian", "pasta"]
        assert video.view_count == 1000
        assert video.status == "ready"
        assert video.published_at is not None and video.published_at.year == 2026
        assert db.scalars(select(VideoMetrics)).one().like_count == 50


def test_register_is_idempotent(app: FastAPI, client: TestClient) -> None:
    client.post("/internal/videos", json=video_body(), headers=AUTH)
    again = video_body(title="New title", tags=["pasta"], metrics={"view_count": 2000})
    response = client.post("/internal/videos", json=again, headers=AUTH)
    assert response.json()["created"] is False
    with _db(app) as db:
        video = db.scalars(select(Video)).one()
        assert video.title == "New title"
        assert [t.name for t in video.tags] == ["pasta"]
        assert video.view_count == 2000
        assert len(db.scalars(select(VideoMetrics)).all()) == 2
        assert len(db.scalars(select(Creator)).all()) == 1
        assert len(db.scalars(select(Tag)).all()) == 3  # old tags stay for other videos


def test_creator_matched_across_videos(app: FastAPI, client: TestClient) -> None:
    client.post("/internal/videos", json=video_body("v1"), headers=AUTH)
    other = video_body("v2")
    other["creator"] = {"name": "Andy Cooks (new name)", "handle": "andy_cooks"}
    client.post("/internal/videos", json=other, headers=AUTH)
    with _db(app) as db:
        creators = db.scalars(select(Creator)).all()
        assert len(creators) == 1
        assert creators[0].name == "Andy Cooks (new name)"


def test_unknown_platform_creates_source(app: FastAPI, client: TestClient) -> None:
    body = video_body(
        platform="tiktok", original_url="https://www.tiktok.com/@x/video/1", creator=None
    )
    assert client.post("/internal/videos", json=body, headers=AUTH).status_code == 200
    with _db(app) as db:
        source = db.scalar(select(Source).where(Source.platform == "tiktok"))
    assert source is not None
    assert source.base_url == "https://www.tiktok.com"
    assert source.name == "Tiktok"


@pytest.mark.parametrize(
    "path", ["/etc/passwd", "../videos/x.mp4", "videos/../../x.mp4", "videos\\x.mp4", " "]
)
def test_unsafe_paths_rejected(client: TestClient, path: str) -> None:
    response = client.post("/internal/videos", json=video_body(file_path=path), headers=AUTH)
    assert response.status_code == 422


def test_bad_platform_rejected(client: TestClient) -> None:
    response = client.post("/internal/videos", json=video_body(platform="You Tube"), headers=AUTH)
    assert response.status_code == 422


def test_metrics_bulk(app: FastAPI, client: TestClient) -> None:
    client.post("/internal/videos", json=video_body("v1"), headers=AUTH)
    body = {
        "items": [
            {"platform": "youtube", "external_id": "v1", "view_count": 9999},
            {"platform": "youtube", "external_id": "nope", "view_count": 1},
            {"platform": "youtube", "external_id": "v1"},  # nothing to record
        ]
    }
    response = client.post("/internal/metrics", json=body, headers=AUTH)
    assert response.json() == {"updated": 1, "missing": ["youtube:nope"]}
    with _db(app) as db:
        video = db.scalars(select(Video)).one()
        assert video.view_count == 9999
        assert video.like_count == 50  # kept from before


def test_older_metrics_do_not_overwrite_newer(app: FastAPI, client: TestClient) -> None:
    client.post("/internal/videos", json=video_body("v1"), headers=AUTH)
    old = {
        "platform": "youtube",
        "external_id": "v1",
        "view_count": 1,
        "fetched_at": "2020-01-01T00:00:00Z",
    }
    client.post("/internal/metrics", json={"items": [old]}, headers=AUTH)
    with _db(app) as db:
        assert db.scalars(select(Video)).one().view_count == 1000


def test_internal_endpoints_need_token(client: TestClient) -> None:
    assert client.post("/internal/videos", json=video_body()).status_code == 401
    assert client.post("/internal/metrics", json={"items": []}).status_code == 401
    assert client.get("/internal/sources").status_code == 401


def test_proxy_choice_per_source(client: TestClient, admin_client: TestClient) -> None:
    # New and seeded sources use the proxy by default.
    listed = client.get("/internal/sources", headers=AUTH).json()
    youtube = next(s for s in listed if s["platform"] == "youtube")
    assert youtube["use_proxy"] is True
    path = f"/api/v1/admin/sources/{youtube['id']}"
    response = admin_client.patch(path, json={"use_proxy": False}, headers=csrf(admin_client))
    assert response.status_code == 200
    assert response.json()["use_proxy"] is False
    listed = client.get("/internal/sources", headers=AUTH).json()
    assert next(s for s in listed if s["platform"] == "youtube")["use_proxy"] is False
    missing = admin_client.patch(
        "/api/v1/admin/sources/999", json={"use_proxy": True}, headers=csrf(admin_client)
    )
    assert missing.status_code == 404


def _yt() -> Source:
    return Source(
        name="YouTube",
        platform="youtube",
        base_url="https://www.youtube.com/",
        creator_url_suffix="/@{name}/shorts",
        tag_url_suffix="/hashtag/{name}/shorts",
    )


def test_build_watch_urls() -> None:
    yt = _yt()
    assert (
        build_watch_url(yt, "creator", "andy_cooks") == "https://www.youtube.com/@andy_cooks/shorts"
    )
    assert (
        build_watch_url(yt, "creator", "@andy_cooks")
        == "https://www.youtube.com/@andy_cooks/shorts"
    )
    assert build_watch_url(yt, "tag", "#pasta") == "https://www.youtube.com/hashtag/pasta/shorts"
    assert build_watch_url(yt, "tag", "comfort food") == (
        "https://www.youtube.com/hashtag/comfort%20food/shorts"
    )
    assert build_watch_url(yt, "tag", "a/b?c") == "https://www.youtube.com/hashtag/a%2Fb%3Fc/shorts"


def test_build_watch_url_errors() -> None:
    yt = _yt()
    yt.tag_url_suffix = ""
    with pytest.raises(SourceError):
        build_watch_url(yt, "tag", "pasta")
    with pytest.raises(SourceError):
        build_watch_url(yt, "creator", "  @ ")
    yt.creator_url_suffix = "/channel"
    with pytest.raises(SourceError):
        build_watch_url(yt, "creator", "x")
