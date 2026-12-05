"""Deleting a video's files: files go, the download record stays (so it's not fetched again)."""

from __future__ import annotations

from fastapi.testclient import TestClient
from sqlalchemy import select

from app.config import Settings
from app.models import DOWNLOAD_DELETED, DOWNLOAD_OK, Download


def _files(settings: Settings, external_id: str) -> list[str]:
    rels = [
        f"videos/youtube/{external_id}.mp4",
        f"thumbs/youtube/{external_id}.jpg",
        f"metadata/youtube/{external_id}.json",
    ]
    for rel in rels:
        path = settings.media_dir / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"x")
    return rels


def test_delete_video_files(client: TestClient, auth: dict[str, str], settings: Settings) -> None:
    rels = _files(settings, "abc")
    with client.app.state.sessionmaker() as db:
        db.add(
            Download(
                platform="youtube",
                external_id="abc",
                file_path=rels[0],
                metadata_path=rels[2],
                status=DOWNLOAD_OK,
            )
        )
        db.commit()
    response = client.delete("/api/videos/youtube/abc", headers=auth)
    assert response.status_code == 200
    assert response.json()["removed"] == sorted(rels)
    assert not any((settings.media_dir / rel).exists() for rel in rels)
    with client.app.state.sessionmaker() as db:
        assert db.scalar(select(Download.status)) == DOWNLOAD_DELETED


def test_unknown_videos_get_a_tombstone(
    client: TestClient, auth: dict[str, str], settings: Settings
) -> None:
    assert client.delete("/api/videos/youtube/never", headers=auth).json() == {"removed": []}
    with client.app.state.sessionmaker() as db:
        record = db.scalar(select(Download).where(Download.external_id == "never"))
        assert record is not None and record.status == DOWNLOAD_DELETED


def test_paths_stay_inside_the_media_folder(
    client: TestClient, auth: dict[str, str], settings: Settings
) -> None:
    outside = settings.media_dir.parent / "outside.mp4"
    outside.write_bytes(b"x")
    assert client.delete("/api/videos/YouTube/abc", headers=auth).status_code == 400
    assert client.delete("/api/videos/youtube/..%2F..%2Foutside", headers=auth).status_code in (
        200,
        404,
    )
    assert outside.exists()


def test_delete_needs_the_token(client: TestClient) -> None:
    assert client.delete("/api/videos/youtube/abc").status_code == 401
