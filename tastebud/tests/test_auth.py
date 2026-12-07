"""Login, sessions, cookies, CSRF, rate limiting and password changes."""

from __future__ import annotations

from collections.abc import Callable
from datetime import timedelta
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select, update

from app.db import utcnow
from app.main import create_app
from app.models import LoginFailure, UserSession
from app.services.auth import CSRF_COOKIE, SESSION_COOKIE, hash_token
from tests.conftest import (
    ADMIN_PASSWORD,
    USER_PASSWORD,
    create_user,
    csrf,
    login,
    make_settings,
)


def test_guest_me_is_null(client: TestClient) -> None:
    response = client.get("/api/v1/auth/me")
    assert response.status_code == 200
    assert response.json() == {
        "user": None,
        "version": "0.0.0-test",
        "watched_seconds": 3.0,
        "videos": True,
    }


def test_login_sets_cookies_and_me(client: TestClient) -> None:
    response = login(client)
    assert response.status_code == 200
    assert response.json()["user"]["username"] == "admin"
    assert client.cookies.get(SESSION_COOKIE)
    assert client.cookies.get(CSRF_COOKIE)
    me = client.get("/api/v1/auth/me").json()
    assert me["user"]["username"] == "admin"


def test_username_is_case_insensitive(client: TestClient) -> None:
    assert login(client, "  ADMIN ").status_code == 200


def test_cookie_flags(tmp_path: Path) -> None:
    app = create_app(make_settings(tmp_path, cookie_secure=True))
    with TestClient(app, base_url="https://testserver") as client:
        response = login(client)
    cookies = response.headers.get_list("set-cookie")
    session = next(c for c in cookies if c.startswith(f"{SESSION_COOKIE}="))
    csrf_cookie = next(c for c in cookies if c.startswith(f"{CSRF_COOKIE}="))
    for cookie in (session, csrf_cookie):
        assert "Secure" in cookie
        assert "samesite=lax" in cookie.lower()
        assert "Max-Age=31536000" in cookie
    assert "HttpOnly" in session
    assert "HttpOnly" not in csrf_cookie


def test_session_token_is_stored_hashed(app: FastAPI, client: TestClient) -> None:
    login(client)
    token = client.cookies.get(SESSION_COOKIE)
    assert token
    with app.state.sessionmaker() as db:
        ids = list(db.scalars(select(UserSession.id)))
    assert ids == [hash_token(token)]


def test_wrong_password(client: TestClient) -> None:
    response = login(client, password="not-the-password")
    assert response.status_code == 401
    assert response.json()["detail"] == "Wrong username or password."


def test_unknown_user_same_message(client: TestClient) -> None:
    response = login(client, "nobody", "whatever-password")
    assert response.status_code == 401
    assert response.json()["detail"] == "Wrong username or password."


def test_form_encoded_login_is_rejected(client: TestClient) -> None:
    # Login only accepts JSON, so a cross-site HTML form can't log someone in.
    response = client.post(
        "/api/v1/auth/login", data={"username": "admin", "password": ADMIN_PASSWORD}
    )
    assert response.status_code == 422


def test_rate_limit_per_account(client: TestClient) -> None:
    for _ in range(5):
        assert login(client, password="wrong-password").status_code == 401
    response = login(client)  # right password, but locked for now
    assert response.status_code == 429
    assert int(response.headers["Retry-After"]) > 0


def test_rate_limit_per_ip(admin_client: TestClient, new_client: Callable[[], TestClient]) -> None:
    create_user(admin_client, "bob")
    other = new_client()
    for i in range(5):
        assert login(other, f"nobody{i}", "wrong-password").status_code == 401
    assert login(other, "bob", USER_PASSWORD).status_code == 429


def test_old_failures_expire(app: FastAPI, client: TestClient) -> None:
    for _ in range(5):
        login(client, password="wrong-password")
    with app.state.sessionmaker() as db:
        db.execute(update(LoginFailure).values(created_at=utcnow() - timedelta(minutes=16)))
        db.commit()
    assert login(client).status_code == 200


def test_success_clears_account_failures(app: FastAPI, client: TestClient) -> None:
    for _ in range(4):
        login(client, password="wrong-password")
    assert login(client).status_code == 200
    with app.state.sessionmaker() as db:
        assert db.scalars(select(LoginFailure)).all() == []


def test_logout(admin_client: TestClient) -> None:
    response = admin_client.post("/api/v1/auth/logout", headers=csrf(admin_client))
    assert response.status_code == 204
    assert admin_client.get("/api/v1/auth/me").json()["user"] is None


def test_logout_needs_csrf(admin_client: TestClient) -> None:
    response = admin_client.post("/api/v1/auth/logout")
    assert response.status_code == 403
    assert admin_client.get("/api/v1/auth/me").json()["user"] is not None


def test_wrong_csrf_rejected(admin_client: TestClient) -> None:
    response = admin_client.post("/api/v1/auth/logout", headers={"X-CSRF-Token": "nope"})
    assert response.status_code == 403


def test_expired_session_is_guest(app: FastAPI, admin_client: TestClient) -> None:
    with app.state.sessionmaker() as db:
        db.execute(update(UserSession).values(expires_at=utcnow() - timedelta(seconds=1)))
        db.commit()
    assert admin_client.get("/api/v1/auth/me").json()["user"] is None


def test_session_slides(app: FastAPI, admin_client: TestClient) -> None:
    old = utcnow() - timedelta(days=2)
    with app.state.sessionmaker() as db:
        db.execute(update(UserSession).values(last_seen_at=old, expires_at=old + timedelta(days=5)))
        db.commit()
    admin_client.get("/api/v1/auth/me")
    with app.state.sessionmaker() as db:
        session = db.scalars(select(UserSession)).one()
    assert session.expires_at > utcnow() + timedelta(days=364)


def test_change_password(admin_client: TestClient, new_client: Callable[[], TestClient]) -> None:
    other_device = new_client()
    assert login(other_device).status_code == 200

    url = "/api/v1/auth/password"
    wrong = {"current_password": "wrong-password", "new_password": "brand-new-password"}
    short = {"current_password": ADMIN_PASSWORD, "new_password": "short"}
    good = {"current_password": ADMIN_PASSWORD, "new_password": "brand-new-password"}
    assert admin_client.post(url, json=wrong, headers=csrf(admin_client)).status_code == 400
    response = admin_client.post(url, json=short, headers=csrf(admin_client))
    assert response.status_code == 400
    assert "12 characters" in response.json()["detail"]
    assert admin_client.post(url, json=good, headers=csrf(admin_client)).status_code == 204

    # This device stays logged in; the other one is logged out.
    assert admin_client.get("/api/v1/auth/me").json()["user"] is not None
    assert other_device.get("/api/v1/auth/me").json()["user"] is None

    fresh = new_client()
    assert login(fresh).status_code == 401
    assert login(fresh, password="brand-new-password").status_code == 200


def test_change_password_needs_login(client: TestClient) -> None:
    response = client.post(
        "/api/v1/auth/password",
        json={"current_password": "x", "new_password": "y"},
    )
    assert response.status_code == 401
