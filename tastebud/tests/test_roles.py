"""Role checks on every admin and internal endpoint, and user management rules."""

from __future__ import annotations

from collections.abc import Callable

import pytest
from fastapi.testclient import TestClient

from tests.conftest import INTERNAL_TOKEN, USER_PASSWORD, create_user, csrf, login

ADMIN_ENDPOINTS = [
    ("GET", "/api/v1/admin/users", None),
    ("POST", "/api/v1/admin/users", {"username": "x1", "password": "x" * 12}),
    ("PATCH", "/api/v1/admin/users/1", {"is_active": True}),
    ("GET", "/api/v1/admin/sources", None),
    ("PATCH", "/api/v1/admin/sources/1", {"use_proxy": True}),
    ("GET", "/api/v1/admin/videos", None),
    ("GET", "/api/v1/admin/tags", None),
    ("GET", "/api/v1/admin/tags/similar", None),
    ("GET", "/api/v1/admin/creators", None),
    ("GET", "/api/v1/admin/visibility", None),
    ("PUT", "/api/v1/admin/visibility/guest", {"mode": "only", "source_ids": []}),
    ("PUT", "/api/v1/admin/visibility/users/1", {"mode": "all"}),
]

# Admin endpoints that call the importer: role checks only (no importer in tests).
IMPORTER_ENDPOINTS = [
    ("GET", "/api/v1/admin/importer/status", None),
    ("POST", "/api/v1/admin/import", {"url": "https://example.com/v"}),
    ("GET", "/api/v1/admin/jobs", None),
    ("GET", "/api/v1/admin/jobs/1", None),
    ("GET", "/api/v1/admin/watches", None),
    ("POST", "/api/v1/admin/watches", {"kind": "url", "url": "https://example.com/p"}),
    ("PATCH", "/api/v1/admin/watches/1", {"enabled": False}),
    ("DELETE", "/api/v1/admin/watches/1", None),
    ("POST", "/api/v1/admin/watches/1/check", None),
    ("GET", "/api/v1/admin/schedule", None),
    ("DELETE", "/api/v1/admin/cooldowns/youtube", None),
    ("GET", "/api/v1/admin/plugins", None),
    ("POST", "/api/v1/admin/plugins?name=x.zip", None),
    ("DELETE", "/api/v1/admin/plugins/x", None),
    ("POST", "/api/v1/admin/plugins/reload", None),
]


@pytest.mark.parametrize(("method", "path", "body"), IMPORTER_ENDPOINTS)
def test_importer_endpoints_need_admin(
    client: TestClient, user_client: TestClient, method: str, path: str, body: dict | None
) -> None:
    guest = TestClient(client.app)
    assert guest.request(method, path, json=body).status_code == 401
    response = user_client.request(method, path, json=body, headers=csrf(user_client))
    assert response.status_code == 403


@pytest.mark.parametrize(("method", "path", "body"), ADMIN_ENDPOINTS)
def test_admin_endpoints_reject_guests(
    client: TestClient, method: str, path: str, body: dict | None
) -> None:
    assert client.request(method, path, json=body).status_code == 401


@pytest.mark.parametrize(("method", "path", "body"), ADMIN_ENDPOINTS)
def test_admin_endpoints_reject_users(
    user_client: TestClient, method: str, path: str, body: dict | None
) -> None:
    response = user_client.request(method, path, json=body, headers=csrf(user_client))
    assert response.status_code == 403


@pytest.mark.parametrize(("method", "path", "body"), ADMIN_ENDPOINTS)
def test_admin_endpoints_allow_admins(
    admin_client: TestClient, method: str, path: str, body: dict | None
) -> None:
    response = admin_client.request(method, path, json=body, headers=csrf(admin_client))
    assert response.status_code in (200, 201)


def test_admin_write_needs_csrf(admin_client: TestClient) -> None:
    response = admin_client.post(
        "/api/v1/admin/users", json={"username": "carol", "password": USER_PASSWORD}
    )
    assert response.status_code == 403


def test_user_sees_own_role(user_client: TestClient) -> None:
    me = user_client.get("/api/v1/auth/me").json()["user"]
    assert me["username"] == "alice"
    assert me["role"] == "user"


def test_create_user_rules(admin_client: TestClient) -> None:
    url = "/api/v1/admin/users"
    headers = csrf(admin_client)
    create_user(admin_client, "Dave.Cooks")
    names = [u["username"] for u in admin_client.get(url).json()]
    assert "dave.cooks" in names

    dup = {"username": "DAVE.COOKS", "password": USER_PASSWORD}
    assert admin_client.post(url, json=dup, headers=headers).status_code == 409
    short = {"username": "erin", "password": "short"}
    assert admin_client.post(url, json=short, headers=headers).status_code == 400
    bad_name = {"username": "no spaces", "password": USER_PASSWORD}
    assert admin_client.post(url, json=bad_name, headers=headers).status_code == 400
    bad_role = {"username": "frank", "password": USER_PASSWORD, "role": "owner"}
    assert admin_client.post(url, json=bad_role, headers=headers).status_code == 422


def test_cannot_remove_last_admin(admin_client: TestClient) -> None:
    me = admin_client.get("/api/v1/auth/me").json()["user"]
    url = f"/api/v1/admin/users/{me['id']}"
    headers = csrf(admin_client)
    for body in ({"role": "user"}, {"is_active": False}):
        response = admin_client.patch(url, json=body, headers=headers)
        assert response.status_code == 400
        assert "at least one active admin" in response.json()["detail"]


def test_can_demote_admin_when_another_exists(admin_client: TestClient) -> None:
    other = create_user(admin_client, "second", role="admin")
    response = admin_client.patch(
        f"/api/v1/admin/users/{other['id']}", json={"role": "user"}, headers=csrf(admin_client)
    )
    assert response.status_code == 200
    assert response.json()["role"] == "user"


def test_disabling_user_logs_them_out(admin_client: TestClient, user_client: TestClient) -> None:
    alice = next(
        u for u in admin_client.get("/api/v1/admin/users").json() if u["username"] == "alice"
    )
    response = admin_client.patch(
        f"/api/v1/admin/users/{alice['id']}",
        json={"is_active": False},
        headers=csrf(admin_client),
    )
    assert response.status_code == 200
    assert user_client.get("/api/v1/auth/me").json()["user"] is None
    assert login(user_client, "alice", USER_PASSWORD).status_code == 401


def test_password_reset_by_admin(
    admin_client: TestClient, new_client: Callable[[], TestClient]
) -> None:
    user = create_user(admin_client, "gina")
    response = admin_client.patch(
        f"/api/v1/admin/users/{user['id']}",
        json={"password": "reset-password-789"},
        headers=csrf(admin_client),
    )
    assert response.status_code == 200
    c = new_client()
    assert login(c, "gina", USER_PASSWORD).status_code == 401
    assert login(c, "gina", "reset-password-789").status_code == 200


def test_update_missing_user(admin_client: TestClient) -> None:
    response = admin_client.patch(
        "/api/v1/admin/users/999", json={"is_active": False}, headers=csrf(admin_client)
    )
    assert response.status_code == 404


@pytest.mark.parametrize(
    "headers",
    [{}, {"Authorization": "Bearer wrong"}, {"Authorization": f"Basic {INTERNAL_TOKEN}"}],
)
def test_internal_rejects_bad_tokens(client: TestClient, headers: dict[str, str]) -> None:
    assert client.get("/internal/ping", headers=headers).status_code == 401


def test_internal_rejects_session_cookie(admin_client: TestClient) -> None:
    assert admin_client.get("/internal/ping").status_code == 401


def test_internal_accepts_token(client: TestClient) -> None:
    response = client.get("/internal/ping", headers={"Authorization": f"Bearer {INTERNAL_TOKEN}"})
    assert response.status_code == 200


@pytest.mark.parametrize("header", ["X-Forwarded-For", "X-Real-IP", "X-Forwarded-Host"])
def test_internal_hidden_through_proxy(client: TestClient, header: str) -> None:
    headers = {"Authorization": f"Bearer {INTERNAL_TOKEN}", header: "203.0.113.9"}
    assert client.get("/internal/ping", headers=headers).status_code == 404


def test_internal_not_in_openapi(client: TestClient) -> None:
    paths = client.get("/api/openapi.json").json()["paths"]
    assert not any(p.startswith("/internal") for p in paths)


# Advanced admin writes: guests and users are refused before anything is looked up.
CATALOGUE_WRITES = [
    ("GET", "/api/v1/admin/videos/1", None),
    ("PATCH", "/api/v1/admin/videos/1", {"title": "x"}),
    ("DELETE", "/api/v1/admin/videos/1", None),
    ("PATCH", "/api/v1/admin/tags/1", {"name": "x"}),
    ("POST", "/api/v1/admin/tags/merge", {"target_id": 1, "source_ids": [2]}),
    ("DELETE", "/api/v1/admin/tags/1", None),
    ("PATCH", "/api/v1/admin/creators/1", {"name": "x"}),
    ("POST", "/api/v1/admin/creators/merge", {"target_id": 1, "source_ids": [2]}),
]


@pytest.mark.parametrize(("method", "path", "body"), CATALOGUE_WRITES)
def test_catalogue_writes_need_admin(
    client: TestClient, user_client: TestClient, method: str, path: str, body: dict | None
) -> None:
    guest = TestClient(client.app)
    assert guest.request(method, path, json=body).status_code == 401
    response = user_client.request(method, path, json=body, headers=csrf(user_client))
    assert response.status_code == 403
