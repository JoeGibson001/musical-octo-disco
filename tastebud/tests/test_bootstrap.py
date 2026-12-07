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
    assert response.json()["user"]["role"] == "superadmin"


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


def test_no_admin_username_creates_nobody(tmp_path: Path) -> None:
    app = create_app(make_settings(tmp_path, admin_username="", admin_password=""))
    with TestClient(app):
        assert _users(app) == []


def test_generated_admin_password(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    app = create_app(make_settings(tmp_path, admin_password=""))
    with caplog.at_level(logging.INFO), TestClient(app) as client:
        path = tmp_path / "initial-admin-password.txt"
        assert path.stat().st_mode & 0o777 == 0o600
        lines = dict(line.split(": ", 1) for line in path.read_text().splitlines() if ": " in line)
        assert lines["username"] == "admin"
        password = lines["password"]
        assert len(password) >= 12
        assert password not in caplog.text
        assert login(client, password=password).status_code == 200


def test_tokens_generated_and_shared(tmp_path: Path) -> None:
    from app.generated_secrets import with_generated_secrets

    secrets_dir = tmp_path / "secrets"
    base = make_settings(
        tmp_path, importer_token="", importer_api_token="", secrets_dir=secrets_dir
    )
    first = with_generated_secrets(base)
    second = with_generated_secrets(base)
    assert len(first.importer_token) == 64
    assert first.importer_token != first.importer_api_token
    assert (second.importer_token, second.importer_api_token) == (
        first.importer_token,
        first.importer_api_token,
    )
    assert (secrets_dir / "importer_token").stat().st_mode & 0o777 == 0o600
    # Values from the environment win over files.
    fixed = with_generated_secrets(make_settings(tmp_path, secrets_dir=secrets_dir))
    assert fixed.importer_token == "internal-test-token"
