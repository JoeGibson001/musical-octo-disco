from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from tests.conftest import make_settings


def test_health_ok(client: TestClient) -> None:
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {
        "status": "ok",
        "service": "tastebud-importer",
        "version": "0.0.0-test",
        "database": "ok",
    }


def test_startup_creates_folders(client: TestClient, settings: Settings) -> None:
    assert settings.plugin_dir.is_dir()
    for path in settings.media_subdirs:
        assert path.is_dir()
    assert (settings.data_dir / "importer.db").is_file()


@pytest.mark.parametrize(
    "headers", [{}, {"Authorization": "Bearer wrong"}, {"Authorization": "Token x"}]
)
def test_api_rejects_bad_tokens(client: TestClient, headers: dict[str, str]) -> None:
    assert client.get("/api/status", headers=headers).status_code == 401


def test_api_status(client: TestClient, auth: dict[str, str]) -> None:
    response = client.get("/api/status", headers=auth)
    assert response.status_code == 200
    body = response.json()
    assert body["version"] == "0.0.0-test"
    assert body["yt_dlp"]  # installed in the image
    assert body["ffmpeg"]  # installed in the image


def test_token_generated_when_not_configured(tmp_path: Path) -> None:
    app = create_app(make_settings(tmp_path, api_token=""))
    token = (tmp_path / "secrets" / "importer_api_token").read_text().strip()
    assert len(token) == 64
    with TestClient(app) as client:
        assert client.get("/api/status", headers={"Authorization": "Bearer "}).status_code == 401
        ok = client.get("/api/status", headers={"Authorization": f"Bearer {token}"})
        assert ok.status_code == 200
