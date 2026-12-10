"""Timed mode's "Time's up" messages: seeded by the migration, edited by super admins on
the admin page, and sent to users with timed mode on."""

from __future__ import annotations

from collections.abc import Callable

from fastapi.testclient import TestClient

from tests.conftest import USER_PASSWORD, create_user, csrf, login
from tests.test_experiments import me_id, put, set_experimental

URL = "/api/v1/admin/rest-messages"


def test_seeded_messages(admin_client: TestClient) -> None:
    messages = admin_client.get(URL).json()
    assert len(messages) == 24
    assert messages[0]["title"] == "Time's up"
    assert messages[0]["body"] == "Tastebud is resting. Go and cook something!"


def test_add_edit_remove(admin_client: TestClient) -> None:
    headers = csrf(admin_client)
    before = len(admin_client.get(URL).json())

    added = admin_client.post(
        URL, json={"title": "  Done   and dusted ", "body": "Go wash up."}, headers=headers
    )
    assert added.status_code == 201, added.text
    message = added.json()
    assert message["title"] == "Done and dusted"  # spaces tidied
    listed = admin_client.get(URL).json()
    assert len(listed) == before + 1
    assert listed[-1]["id"] == message["id"]  # new ones go at the end

    patched = admin_client.patch(
        f"{URL}/{message['id']}", json={"body": "Go dry up."}, headers=headers
    )
    assert patched.status_code == 200
    assert patched.json() == {"id": message["id"], "title": "Done and dusted", "body": "Go dry up."}

    for bad in (
        {"title": "   ", "body": "x"},
        {"title": "x" * 61, "body": "x"},
        {"title": "x", "body": "y" * 201},
    ):
        assert admin_client.post(URL, json=bad, headers=headers).status_code == 400, bad
    assert (
        admin_client.patch(
            f"{URL}/{message['id']}", json={"title": ""}, headers=headers
        ).status_code
        == 400
    )

    assert admin_client.delete(f"{URL}/{message['id']}", headers=headers).status_code == 204
    assert len(admin_client.get(URL).json()) == before
    assert admin_client.delete(f"{URL}/{message['id']}", headers=headers).status_code == 404
    assert (
        admin_client.patch(
            f"{URL}/{message['id']}", json={"title": "x"}, headers=headers
        ).status_code
        == 404
    )


def test_super_admins_only(admin_client: TestClient, new_client: Callable[[], TestClient]) -> None:
    first = admin_client.get(URL).json()[0]["id"]
    for role in ("admin", "requester", "user"):
        create_user(admin_client, f"x{role}", role=role)
        other = new_client()
        assert login(other, f"x{role}", USER_PASSWORD).status_code == 200
        headers = csrf(other)
        assert other.get(URL).status_code == 403, role
        assert other.post(URL, json={"title": "a", "body": "b"}, headers=headers).status_code == 403
        assert (
            other.patch(f"{URL}/{first}", json={"title": "a"}, headers=headers).status_code == 403
        )
        assert other.delete(f"{URL}/{first}", headers=headers).status_code == 403
    assert new_client().get(URL).status_code == 401


def test_users_with_timed_mode_get_them(admin_client: TestClient, user_client: TestClient) -> None:
    set_experimental(admin_client, me_id(user_client), True)
    assert user_client.get("/api/v1/experiments").json()["rest_messages"] == []
    data = put(user_client, {"timed_enabled": True}).json()
    assert len(data["rest_messages"]) == 24

    headers = csrf(admin_client)
    for m in admin_client.get(URL).json():
        admin_client.delete(f"{URL}/{m['id']}", headers=headers)
    admin_client.post(URL, json={"title": "Only one", "body": "Just this."}, headers=headers)
    messages = user_client.get("/api/v1/experiments").json()["rest_messages"]
    assert [(m["title"], m["body"]) for m in messages] == [("Only one", "Just this.")]
