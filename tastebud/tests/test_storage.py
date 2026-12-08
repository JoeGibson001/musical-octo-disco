"""Admin > Storage: space used by Tastebud's media and data, and free space."""

from __future__ import annotations

from collections.abc import Callable

from fastapi.testclient import TestClient

from app.config import Settings
from tests.conftest import USER_PASSWORD, create_user, login
from tests.test_feed import VIDEO_BYTES, add_video


def test_storage_adds_up_media_and_data(admin_client: TestClient, settings: Settings) -> None:
    add_video(admin_client, settings, "a1", 100)
    add_video(admin_client, settings, "a2", 100)
    (settings.media_dir / "stray.txt").write_bytes(b"12345")
    backups = settings.data_dir / "backups"
    backups.mkdir()
    (backups / "tastebud-1.db").write_bytes(b"x" * 1000)

    response = admin_client.get("/api/v1/admin/storage")
    assert response.status_code == 200, response.text
    data = response.json()
    media = {u["key"]: (u["bytes"], u["files"]) for u in data["media"]}
    assert media["videos"] == (2 * len(VIDEO_BYTES), 2)
    assert media["thumbs"][1] == 2
    assert media["metadata"] == (0, 0)  # the test videos have no metadata file
    assert media["other"] == (5, 1)
    stored = {u["key"]: (u["bytes"], u["files"]) for u in data["data"]}
    assert stored["database"][0] > 0
    assert stored["backups"] == (1000, 1)
    # Media and data are on the same disk here: one disk, with the room left on it.
    assert [d["key"] for d in data["disks"]] == ["media"]
    disk = data["disks"][0]
    assert disk["total"] >= disk["used"] > 0
    assert disk["free"] > 0


def test_storage_is_for_super_admins_only(
    admin_client: TestClient, new_client: Callable[[], TestClient]
) -> None:
    for role in ("admin", "requester", "user"):
        create_user(admin_client, f"x{role}", role=role)
        other = new_client()
        assert login(other, f"x{role}", USER_PASSWORD).status_code == 200
        assert other.get("/api/v1/admin/storage").status_code == 403, role
    assert new_client().get("/api/v1/admin/storage").status_code == 401
