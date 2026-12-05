from __future__ import annotations

import subprocess
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app

API_TOKEN = "importer-api-test-token"


def make_settings(tmp_path: Path, **overrides: Any) -> Settings:
    values: dict[str, Any] = {
        "data_dir": tmp_path / "data",
        "media_dir": tmp_path / "media",
        "secrets_dir": tmp_path / "secrets",
        "api_token": API_TOKEN,
        "tastebud_url": "http://tastebud.invalid",
        "tastebud_token": "internal-test-token",
        "sleep_requests": 0,
        "sleep_interval": 0,
        "max_sleep_interval": 0,
        "start_worker": False,
        "version": "0.0.0-test",
    }
    values.update(overrides)
    return Settings(**values)


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return make_settings(tmp_path)


@pytest.fixture
def client(settings: Settings) -> Iterator[TestClient]:
    with TestClient(create_app(settings)) as c:
        yield c


@pytest.fixture
def auth() -> dict[str, str]:
    return {"Authorization": f"Bearer {API_TOKEN}"}


def _make_clip(path: Path, vcodec: str, acodec: str, size: str = "108x192") -> Path:
    cmd = [
        "ffmpeg", "-y", "-v", "error",
        "-f", "lavfi", "-i", f"testsrc=size={size}:rate=10",
        "-f", "lavfi", "-i", "sine=frequency=440",
        "-t", "1", "-c:v", vcodec, "-c:a", acodec, "-pix_fmt", "yuv420p", str(path),
    ]  # fmt: skip
    subprocess.run(cmd, check=True, capture_output=True)
    return path


@pytest.fixture(scope="session")
def h264_clip(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return _make_clip(tmp_path_factory.mktemp("clips") / "h264.mp4", "libx264", "aac")


@pytest.fixture(scope="session")
def vp9_clip(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return _make_clip(tmp_path_factory.mktemp("clips") / "vp9.webm", "libvpx-vp9", "libopus")
