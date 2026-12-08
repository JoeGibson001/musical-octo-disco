from __future__ import annotations

import shutil
import sqlite3
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.config import Settings
from app.db import run_migrations
from app.main import create_app
from app.services.auth import CSRF_COOKIE, CSRF_HEADER

ADMIN_USERNAME = "admin"
ADMIN_PASSWORD = "admin-password-123"
USER_PASSWORD = "user-password-123"
INTERNAL_TOKEN = "internal-test-token"


# A database with every migration run, made once per test run (see migrated_template).
# Each test gets a copy instead of running all the migrations again (about 0.7 s each).
_template: Path | None = None


@pytest.fixture(scope="session", autouse=True)
def migrated_template(tmp_path_factory: pytest.TempPathFactory) -> Path:
    global _template
    path = tmp_path_factory.mktemp("template") / "tastebud.db"
    run_migrations(f"sqlite:///{path.as_posix()}")
    # Fold the write-ahead log into the file, so copying the one file is enough.
    with sqlite3.connect(path) as conn:
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        conn.execute("PRAGMA journal_mode=DELETE")
    conn.close()
    _template = path
    return path


def make_settings(tmp_path: Path, **overrides: Any) -> Settings:
    db_path = tmp_path / "tastebud.db"
    if _template is not None and "database_url" not in overrides and not db_path.exists():
        tmp_path.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(_template, db_path)
    values: dict[str, Any] = {
        "data_dir": tmp_path,
        "media_dir": tmp_path / "media",
        "secrets_dir": tmp_path / "secrets",
        "database_url": f"sqlite:///{(tmp_path / 'tastebud.db').as_posix()}",
        "admin_username": ADMIN_USERNAME,
        "admin_password": ADMIN_PASSWORD,
        "importer_token": INTERNAL_TOKEN,
        "importer_api_token": "importer-api-test-token",
        "importer_url": "http://importer.invalid",
        "cookie_secure": False,
        # The startup refresh runs on a thread every test would wait for when it stops.
        "refresh_on_start": False,
        "version": "0.0.0-test",
    }
    values.update(overrides)
    return Settings(**values)


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return make_settings(tmp_path)


@pytest.fixture
def app(settings: Settings) -> FastAPI:
    return create_app(settings)


@pytest.fixture
def client(app: FastAPI) -> Iterator[TestClient]:
    with TestClient(app) as c:
        yield c


@pytest.fixture
def new_client(app: FastAPI, client: TestClient) -> Callable[[], TestClient]:
    """Extra clients (own cookie jar) on the same, already started, app."""
    return lambda: TestClient(app)


def csrf(client: TestClient) -> dict[str, str]:
    return {CSRF_HEADER: client.cookies.get(CSRF_COOKIE) or ""}


def login(client: TestClient, username: str = ADMIN_USERNAME, password: str = ADMIN_PASSWORD):
    return client.post("/api/v1/auth/login", json={"username": username, "password": password})


@pytest.fixture
def admin_client(client: TestClient) -> TestClient:
    assert login(client).status_code == 200
    return client


def create_user(
    admin_client: TestClient, username: str, password: str = USER_PASSWORD, role: str = "user"
) -> dict[str, Any]:
    response = admin_client.post(
        "/api/v1/admin/users",
        json={"username": username, "password": password, "role": role},
        headers=csrf(admin_client),
    )
    assert response.status_code == 201, response.text
    return response.json()


@pytest.fixture
def user_client(admin_client: TestClient, new_client: Callable[[], TestClient]) -> TestClient:
    create_user(admin_client, "alice")
    c = new_client()
    assert login(c, "alice", USER_PASSWORD).status_code == 200
    return c
