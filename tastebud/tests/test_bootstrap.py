"""First admin created from env on first start."""

from __future__ import annotations

import logging
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from app.models import User
from tests.conftest import ADMIN_PASSWORD, login, make_settings


def _users(app) -> list[User]:
    with app.state.sessionmaker() as db:
        return list(db.query(User).all())


def test_first_admin_created(client: TestClient) -> None:
    response = login(client)
    assert response.status_code == 200
    assert response.json()["user"]["role"] == "admin"


def test_restart_does_not_recreate_or_reset_admin(tmp_path: Path) -> None:
    app = create_app(make_settings(tmp_path))
    with TestClient(app):
        pass
    # A second start with a different ADMIN_PASSWORD changes nothing.
    app2 = create_app(make_settings(tmp_path, admin_password="another-password-456"))
    with TestClient(app2) as client:
        assert len(_users(app2)) == 1
        assert login(client, password="another-password-456").status_code == 401
        assert login(client, password=ADMIN_PASSWORD).status_code == 200


def test_short_admin_password_is_refused(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    app = create_app(make_settings(tmp_path, admin_password="short"))
    with caplog.at_level(logging.ERROR), TestClient(app):
        assert _users(app) == []
    assert "Could not create the first admin" in caplog.text
    assert "short" not in caplog.text  # the password itself is never logged


def test_no_admin_env_creates_nobody(tmp_path: Path) -> None:
    app = create_app(make_settings(tmp_path, admin_username="", admin_password=""))
    with TestClient(app):
        assert _users(app) == []
