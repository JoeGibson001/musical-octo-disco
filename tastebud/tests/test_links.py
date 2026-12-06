"""Linked accounts: link codes, comparing recipe likes, "It's a match", new matches."""

from __future__ import annotations

from collections.abc import Callable
from datetime import timedelta

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.db import utcnow
from app.models import LinkInvite
from app.services import links
from tests.conftest import USER_PASSWORD, create_user, csrf, login
from tests.test_feed import ids
from tests.test_recipes import add_recipe, verdict


def invite(client: TestClient) -> str:
    response = client.post("/api/v1/links/invite", headers=csrf(client))
    assert response.status_code == 200, response.text
    code = response.json()["code"]
    assert len(code) == 9 and code[4] == "-"
    return code


def enter(client: TestClient, code: str) -> object:
    return client.post("/api/v1/links", json={"code": code}, headers=csrf(client))


def link(a: TestClient, b: TestClient) -> None:
    response = enter(b, invite(a))
    assert response.status_code == 201, response.text


@pytest.fixture
def bob_client(admin_client: TestClient, new_client: Callable[[], TestClient]) -> TestClient:
    create_user(admin_client, "bob")
    c = new_client()
    assert login(c, "bob", USER_PASSWORD).status_code == 200
    return c


def user_id(client: TestClient) -> int:
    return client.get("/api/v1/auth/me").json()["user"]["id"]


def test_linking_with_a_code(
    app: FastAPI, admin_client: TestClient, user_client: TestClient, bob_client: TestClient
) -> None:
    assert admin_client.get("/api/v1/links").json()["links"] == []
    code = invite(admin_client)
    assert admin_client.get("/api/v1/links").json()["invite_expires_at"] is not None

    # Your own code, a wrong one, then the right one typed loosely.
    assert "own code" in enter(admin_client, code).json()["detail"]
    assert enter(user_client, "ZZZZ-ZZZZ").status_code == 400
    response = enter(user_client, f" {code.lower().replace('-', ' ')} ")
    assert response.status_code == 201, response.text
    assert response.json()["username"] == "admin"

    mine = admin_client.get("/api/v1/links").json()
    assert [x["username"] for x in mine["links"]] == ["alice"]
    assert mine["invite_expires_at"] is None  # a code works once
    assert [x["username"] for x in user_client.get("/api/v1/links").json()["links"]] == ["admin"]
    assert enter(bob_client, code).status_code == 400

    # Already linked.
    again = enter(user_client, invite(admin_client))
    assert again.status_code == 400 and "already linked" in again.json()["detail"]

    # An old code stops working.
    code = invite(admin_client)
    with app.state.sessionmaker() as db:
        db.get(LinkInvite, user_id(admin_client)).expires_at = utcnow() - timedelta(seconds=1)
        db.commit()
    assert enter(bob_client, code).status_code == 400

    # A new code replaces the old one; cancelling removes it.
    first = invite(admin_client)
    invite(admin_client)
    assert enter(bob_client, first).status_code == 400
    assert (
        admin_client.delete("/api/v1/links/invite", headers=csrf(admin_client)).status_code == 204
    )
    assert admin_client.get("/api/v1/links").json()["invite_expires_at"] is None

    # Either side can unlink.
    alice = user_id(user_client)
    assert (
        admin_client.delete(f"/api/v1/links/{alice}", headers=csrf(admin_client)).status_code == 204
    )
    assert user_client.get("/api/v1/links").json()["links"] == []
    assert (
        admin_client.delete(f"/api/v1/links/{alice}", headers=csrf(admin_client)).status_code == 404
    )


def test_guests_cannot_link(client: TestClient) -> None:
    assert client.get("/api/v1/links").status_code == 401
    assert client.post("/api/v1/links/invite", headers=csrf(client)).status_code == 401


def test_its_a_match(
    app: FastAPI,
    admin_client: TestClient,
    user_client: TestClient,
    bob_client: TestClient,
    settings,
) -> None:
    pie = add_recipe(admin_client, settings, "pie")
    stew = add_recipe(admin_client, settings, "stew")
    link(admin_client, user_client)

    assert verdict(user_client, pie, "like").json()["matches"] == []
    match = verdict(admin_client, pie, "like").json()
    assert [m["username"] for m in match["matches"]] == ["alice"]
    # Liking again isn't a new match; bob isn't linked, so his like never is.
    assert verdict(admin_client, pie, "like").json()["matches"] == []
    assert verdict(bob_client, pie, "like").json()["matches"] == []
    # A dislike never matches; changing it to a like does.
    verdict(user_client, stew, "like")
    assert verdict(admin_client, stew, "dislike").json()["matches"] == []
    assert len(verdict(admin_client, stew, "like").json()["matches"]) == 1


def test_compare_and_feeds(
    app: FastAPI,
    admin_client: TestClient,
    user_client: TestClient,
    bob_client: TestClient,
    settings,
) -> None:
    a, b, c, d = (add_recipe(admin_client, settings, s) for s in ("a", "b", "c", "d"))
    link(admin_client, user_client)
    alice = user_id(user_client)
    admin = user_id(admin_client)
    verdict(admin_client, a, "like")
    verdict(admin_client, b, "like")
    verdict(admin_client, c, "dislike")
    verdict(user_client, b, "like")
    verdict(user_client, a, "like")
    verdict(user_client, c, "like")
    verdict(user_client, d, "like")

    row = admin_client.get("/api/v1/links").json()["links"][0]
    assert (row["you_like"], row["they_like"], row["both_like"], row["to_try"]) == (2, 4, 2, 1)

    # Both like: newest match first (alice liked a after b).
    body = admin_client.get(f"/api/v1/recipes/feed?filter=match:{alice}").json()
    assert [r["id"] for r in body["items"]] == [a, b]
    assert body["title"] == "You and alice both like"
    assert ids(user_client.get(f"/api/v1/recipes/feed?filter=match:{admin}")) == [a, b]

    # Theirs to try: alice likes it and admin hasn't judged it (c was disliked).
    body = admin_client.get(f"/api/v1/recipes/feed?filter=partner:{alice}").json()
    assert [r["id"] for r in body["items"]] == [d]
    assert body["title"] == "alice's likes"

    # Not linked, a guest, or the video feed: no.
    assert bob_client.get(f"/api/v1/recipes/feed?filter=match:{alice}").status_code == 404
    assert bob_client.get(f"/api/v1/recipes/feed?filter=partner:{alice}").status_code == 404
    guest = TestClient(app)
    assert guest.get(f"/api/v1/recipes/feed?filter=match:{alice}").status_code == 404
    assert admin_client.get(f"/api/v1/feed?filter=match:{alice}").status_code == 400

    admin_client.delete(f"/api/v1/links/{alice}", headers=csrf(admin_client))
    assert admin_client.get(f"/api/v1/recipes/feed?filter=match:{alice}").status_code == 404


def test_new_matches_while_away(
    app: FastAPI, admin_client: TestClient, user_client: TestClient, settings
) -> None:
    old = add_recipe(admin_client, settings, "old")
    new = add_recipe(admin_client, settings, "new")
    # Both liked before linking: in the both-like list, but not "new".
    verdict(admin_client, old, "like")
    verdict(user_client, old, "like")
    link(admin_client, user_client)

    verdict(admin_client, new, "like")
    verdict(user_client, new, "like")  # alice sees "It's a match" now
    waiting = admin_client.get("/api/v1/recipes/matches/new").json()
    assert waiting["total"] == 1
    assert [(m["recipe"]["id"], m["user"]["username"]) for m in waiting["items"]] == [
        (new, "alice")
    ]
    assert user_client.get("/api/v1/recipes/matches/new").json()["total"] == 0

    seen = admin_client.post("/api/v1/recipes/matches/seen", headers=csrf(admin_client))
    assert seen.status_code == 204
    assert admin_client.get("/api/v1/recipes/matches/new").json()["items"] == []


def test_code_format() -> None:
    assert links.normalise_code(" abcd-efgh ") == "ABCDEFGH"
    assert links.format_code("ABCDEFGH") == "ABCD-EFGH"
    assert not set("01ILO") & set(links.CODE_ALPHABET)
