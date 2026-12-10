"""Phase 5: collections, moods, history feeds and the Taste screen."""

from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.config import Settings
from app.models import Creator, Tag
from tests.conftest import USER_PASSWORD, create_user, csrf, login
from tests.test_feed import add_video, ids
from tests.test_verdicts import verdict, view

USER_ENDPOINTS = [
    ("GET", "/api/v1/collections", None),
    ("POST", "/api/v1/collections", {"name": "Dinner"}),
    ("PATCH", "/api/v1/collections/1", {"name": "x"}),
    ("DELETE", "/api/v1/collections/1", None),
    ("PUT", "/api/v1/collections/1/items/1", None),
    ("DELETE", "/api/v1/collections/1/items/1", None),
    ("GET", "/api/v1/moods", None),
    ("POST", "/api/v1/moods", {"name": "Comfort"}),
    ("PATCH", "/api/v1/moods/1", {"name": "x"}),
    ("DELETE", "/api/v1/moods/1", None),
    ("GET", "/api/v1/hidden", None),
    ("PUT", "/api/v1/hidden/creator/1", None),
    ("DELETE", "/api/v1/hidden/creator/1", None),
]


@pytest.mark.parametrize(("method", "path", "body"), USER_ENDPOINTS)
def test_library_endpoints_need_login(
    client: TestClient, method: str, path: str, body: dict | None
) -> None:
    assert client.request(method, path, json=body).status_code == 401


def test_library_writes_need_csrf(user_client: TestClient) -> None:
    assert user_client.post("/api/v1/collections", json={"name": "x"}).status_code == 403


def entity_id(app: FastAPI, model: type[Creator] | type[Tag], name: str) -> int:
    with app.state.sessionmaker() as db:
        column = model.handle if model is Creator else model.name
        return db.query(model.id).filter(column == name).scalar()


# --- collections -----------------------------------------------------------------------


def collections(client: TestClient, **params) -> dict[str, dict]:
    response = client.get("/api/v1/collections", params=params)
    assert response.status_code == 200, response.text
    return {c["name"]: c for c in response.json()}


def test_builtin_collections_listed_first(user_client: TestClient) -> None:
    listed = user_client.get("/api/v1/collections").json()
    assert [(c["name"], c["kind"], c["can_add"], c["editable"]) for c in listed] == [
        ("Liked", "liked", False, False),
        ("Favourites", "favourites", True, False),
    ]


def test_collection_crud(user_client: TestClient) -> None:
    h = csrf(user_client)
    made = user_client.post(
        "/api/v1/collections", json={"name": "  Weeknight   dinners "}, headers=h
    )
    assert made.status_code == 201, made.text
    cid = made.json()["id"]
    assert made.json()["name"] == "Weeknight dinners"
    assert made.json()["editable"] is True
    assert list(collections(user_client)) == ["Liked", "Favourites", "Weeknight dinners"]

    dup = user_client.post("/api/v1/collections", json={"name": "weeknight DINNERS"}, headers=h)
    assert dup.status_code == 400
    assert (
        user_client.post("/api/v1/collections", json={"name": "   "}, headers=h).status_code == 400
    )

    renamed = user_client.patch(f"/api/v1/collections/{cid}", json={"name": "Quick"}, headers=h)
    assert renamed.status_code == 200
    assert renamed.json()["name"] == "Quick"

    assert user_client.delete(f"/api/v1/collections/{cid}", headers=h).status_code == 204
    assert list(collections(user_client)) == ["Liked", "Favourites"]


def test_builtin_collections_cannot_be_renamed_or_deleted(user_client: TestClient) -> None:
    h = csrf(user_client)
    for name, c in collections(user_client).items():
        path = f"/api/v1/collections/{c['id']}"
        assert user_client.patch(path, json={"name": "Other"}, headers=h).status_code == 400
        assert user_client.delete(path, headers=h).status_code == 400
        # Re-saving the same name, or moving it, is fine.
        assert (
            user_client.patch(path, json={"name": name, "sort_order": 5}, headers=h).status_code
            == 200
        )


def test_collections_are_private(
    admin_client: TestClient, user_client: TestClient, settings: Settings
) -> None:
    vid = add_video(admin_client, settings, "a", 10)
    theirs = collections(admin_client)["Favourites"]["id"]
    h = csrf(user_client)
    assert (
        user_client.patch(
            f"/api/v1/collections/{theirs}", json={"sort_order": 1}, headers=h
        ).status_code
        == 404
    )
    assert (
        user_client.put(f"/api/v1/collections/{theirs}/items/{vid}", headers=h).status_code == 404
    )
    assert (
        user_client.get("/api/v1/feed", params={"filter": f"collection:{theirs}"}).status_code
        == 404
    )
    guest = TestClient(admin_client.app)
    assert guest.get("/api/v1/feed", params={"filter": f"collection:{theirs}"}).status_code == 404


def test_add_and_remove_items(
    admin_client: TestClient, user_client: TestClient, settings: Settings
) -> None:
    a = add_video(admin_client, settings, "a", 10)
    b = add_video(admin_client, settings, "b", 20)
    h = csrf(user_client)
    fav = collections(user_client)["Favourites"]
    path = f"/api/v1/collections/{fav['id']}/items"
    assert user_client.put(f"{path}/{a}", headers=h).json()["contains"] is True
    assert user_client.put(f"{path}/{a}", headers=h).status_code == 200  # no-op
    assert user_client.put(f"{path}/{b}", headers=h).status_code == 200
    assert user_client.put(f"{path}/999", headers=h).status_code == 404

    listed = collections(user_client, video_id=a)
    assert listed["Favourites"]["contains"] is True
    assert listed["Liked"]["contains"] is False
    assert listed["Favourites"]["count"] == 2
    assert listed["Favourites"]["cover_url"] == f"/media/thumbs/{b}"

    # Most recently added first.
    feed = user_client.get("/api/v1/feed", params={"filter": f"collection:{fav['id']}"})
    assert ids(feed) == [b, a]
    assert feed.json()["title"] == "Favourites"

    assert user_client.delete(f"{path}/{b}", headers=h).json()["contains"] is False
    assert ids(user_client.get("/api/v1/feed", params={"filter": f"collection:{fav['id']}"})) == [a]


def test_liked_is_filled_by_likes_only(
    admin_client: TestClient, user_client: TestClient, settings: Settings
) -> None:
    a = add_video(admin_client, settings, "a", 10)
    h = csrf(user_client)
    liked = collections(user_client)["Liked"]["id"]
    assert user_client.put(f"/api/v1/collections/{liked}/items/{a}", headers=h).status_code == 400
    verdict(user_client, a, "like")
    assert ids(user_client.get("/api/v1/feed", params={"filter": f"collection:{liked}"})) == [a]
    assert (
        user_client.delete(f"/api/v1/collections/{liked}/items/{a}", headers=h).status_code == 400
    )
    verdict(user_client, a, None)
    assert ids(user_client.get("/api/v1/feed", params={"filter": f"collection:{liked}"})) == []


def test_collection_feed_follows_visibility(
    admin_client: TestClient, user_client: TestClient, settings: Settings
) -> None:
    a = add_video(admin_client, settings, "a", 10)
    h = csrf(user_client)
    fav = collections(user_client)["Favourites"]["id"]
    user_client.put(f"/api/v1/collections/{fav}/items/{a}", headers=h)
    alice = next(
        u for u in admin_client.get("/api/v1/admin/users").json() if u["username"] == "alice"
    )
    admin_client.put(
        f"/api/v1/admin/visibility/users/{alice['id']}",
        json={"mode": "only", "source_ids": []},
        headers=csrf(admin_client),
    )
    assert ids(user_client.get("/api/v1/feed", params={"filter": f"collection:{fav}"})) == []
    assert collections(user_client)["Favourites"]["count"] == 0


# --- moods -------------------------------------------------------------------------------


def test_mood_crud_and_feed(
    app: FastAPI, admin_client: TestClient, user_client: TestClient, settings: Settings
) -> None:
    curry = add_video(admin_client, settings, "curry", 50, tags=["curry"], creator="someone")
    pie = add_video(admin_client, settings, "pie", 10, tags=["pie"], creator="someone")
    andy = add_video(admin_client, settings, "andy", 30, tags=["salad"], creator="andy_cooks")
    add_video(admin_client, settings, "other", 99, tags=["salad"], creator="someone")
    tag_curry = entity_id(app, Tag, "curry")
    tag_pie = entity_id(app, Tag, "pie")
    creator_andy = entity_id(app, Creator, "andy_cooks")

    h = csrf(user_client)
    made = user_client.post(
        "/api/v1/moods",
        json={
            "name": "Comfort food",
            "icon": "\U0001f372",
            "rules": [
                {"entity_type": "tag", "entity_id": tag_curry},
                {"entity_type": "tag", "entity_id": tag_pie},
                {"entity_type": "creator", "entity_id": creator_andy},
                {"entity_type": "tag", "entity_id": tag_pie},
            ],
        },
        headers=h,
    )
    assert made.status_code == 201, made.text
    mood = made.json()
    assert [(r["entity_type"], r["name"]) for r in mood["rules"]] == [
        ("creator", "Andy_Cooks"),
        ("tag", "curry"),
        ("tag", "pie"),
    ]
    feed = user_client.get("/api/v1/feed", params={"filter": f"mood:{mood['id']}"})
    assert ids(feed) == [curry, andy, pie]
    assert feed.json()["title"] == "\U0001f372 Comfort food"

    # Moods show only new videos by default; with that off, watched ones stay in.
    verdict(user_client, curry, "dislike")
    params = {"filter": f"mood:{mood['id']}"}
    assert curry not in ids(user_client.get("/api/v1/feed", params=params))
    assert curry in ids(user_client.get("/api/v1/feed", params={**params, "new_only": "false"}))

    changed = user_client.patch(
        f"/api/v1/moods/{mood['id']}",
        json={"name": "Pies", "rules": [{"entity_type": "tag", "entity_id": tag_pie}]},
        headers=h,
    )
    assert changed.status_code == 200
    assert [r["name"] for r in changed.json()["rules"]] == ["pie"]
    assert ids(user_client.get("/api/v1/feed", params={"filter": f"mood:{mood['id']}"})) == [pie]

    listed = user_client.get("/api/v1/moods").json()
    assert [m["name"] for m in listed] == ["Pies"]
    assert user_client.delete(f"/api/v1/moods/{mood['id']}", headers=h).status_code == 204
    assert user_client.get("/api/v1/moods").json() == []
    assert (
        user_client.get("/api/v1/feed", params={"filter": f"mood:{mood['id']}"}).status_code == 404
    )


def test_mood_rules_are_checked(user_client: TestClient) -> None:
    h = csrf(user_client)
    bad = user_client.post(
        "/api/v1/moods",
        json={"name": "X", "rules": [{"entity_type": "tag", "entity_id": 999}]},
        headers=h,
    )
    assert bad.status_code == 400
    assert user_client.post("/api/v1/moods", json={"name": " "}, headers=h).status_code == 400
    empty = user_client.post("/api/v1/moods", json={"name": "Empty"}, headers=h)
    assert empty.status_code == 201
    assert (
        ids(user_client.get("/api/v1/feed", params={"filter": f"mood:{empty.json()['id']}"})) == []
    )
    assert user_client.post("/api/v1/moods", json={"name": "empty"}, headers=h).status_code == 400


def test_moods_are_private(admin_client: TestClient, user_client: TestClient) -> None:
    mine = admin_client.post("/api/v1/moods", json={"name": "Mine"}, headers=csrf(admin_client))
    mid = mine.json()["id"]
    assert user_client.get("/api/v1/feed", params={"filter": f"mood:{mid}"}).status_code == 404
    assert user_client.delete(f"/api/v1/moods/{mid}", headers=csrf(user_client)).status_code == 404
    assert user_client.get("/api/v1/moods").json() == []


# --- history -----------------------------------------------------------------------------


def test_disliked_and_history_feeds(
    admin_client: TestClient, user_client: TestClient, settings: Settings
) -> None:
    a = add_video(admin_client, settings, "a", 10)
    b = add_video(admin_client, settings, "b", 20)
    c = add_video(admin_client, settings, "c", 30)
    add_video(admin_client, settings, "d", 40)
    verdict(user_client, a, "dislike")
    view(user_client, b, 1.0)  # not watched yet
    view(user_client, c, 5.0)
    verdict(user_client, b, "like")

    disliked = user_client.get("/api/v1/feed", params={"filter": "disliked"})
    assert ids(disliked) == [a]
    assert disliked.json()["title"] == "Disliked"
    assert disliked.json()["filter"] == "disliked"

    history = user_client.get("/api/v1/feed", params={"filter": "history"})
    assert ids(history) == [b, c, a]
    assert history.json()["title"] == "History"

    guest = TestClient(admin_client.app)
    assert guest.get("/api/v1/feed", params={"filter": "history"}).status_code == 404
    assert user_client.get("/api/v1/feed", params={"filter": "liked:1"}).status_code == 400


# --- taste: hiding and search ------------------------------------------------------------


def test_hiding_a_creator_or_tag(
    app: FastAPI, admin_client: TestClient, user_client: TestClient, settings: Settings
) -> None:
    a = add_video(admin_client, settings, "a", 30, tags=["pasta"], creator="andy_cooks")
    b = add_video(admin_client, settings, "b", 20, tags=["pie"], creator="someone")
    c = add_video(admin_client, settings, "c", 10, tags=["pasta", "salad"], creator="someone")
    andy = entity_id(app, Creator, "andy_cooks")
    salad = entity_id(app, Tag, "salad")
    h = csrf(user_client)
    mood = user_client.post(
        "/api/v1/moods",
        json={
            "name": "All",
            "rules": [{"entity_type": "tag", "entity_id": entity_id(app, Tag, "pasta")}],
        },
        headers=h,
    ).json()

    assert user_client.put(f"/api/v1/hidden/creator/{andy}", headers=h).status_code == 204
    assert user_client.put(f"/api/v1/hidden/creator/{andy}", headers=h).status_code == 204
    assert user_client.put(f"/api/v1/hidden/tag/{salad}", headers=h).status_code == 204
    assert user_client.put("/api/v1/hidden/tag/999", headers=h).status_code == 404
    assert user_client.put("/api/v1/hidden/mood/1", headers=h).status_code == 422

    assert ids(user_client.get("/api/v1/feed")) == [b]
    assert ids(user_client.get("/api/v1/feed", params={"filter": f"mood:{mood['id']}"})) == []
    # A feed opened on purpose still shows them.
    assert ids(user_client.get("/api/v1/feed", params={"filter": f"creator:{andy}"})) == [a]
    # Other users aren't affected.
    assert ids(admin_client.get("/api/v1/feed")) == [a, b, c]

    hidden = user_client.get("/api/v1/hidden").json()
    assert {(x["entity_type"], x["name"]) for x in hidden} == {
        ("creator", "Andy_Cooks"),
        ("tag", "salad"),
    }

    verdict(user_client, a, "like")
    creators = user_client.get("/api/v1/scores", params={"type": "creator"}).json()
    assert creators[0]["hidden"] is True

    assert user_client.delete(f"/api/v1/hidden/creator/{andy}", headers=h).status_code == 204
    assert user_client.delete(f"/api/v1/hidden/tag/{salad}", headers=h).status_code == 204
    assert ids(user_client.get("/api/v1/feed")) == [b, c]


def test_search_creators_and_tags(
    admin_client: TestClient, user_client: TestClient, settings: Settings
) -> None:
    add_video(admin_client, settings, "a", 10, tags=["pasta", "pie"], creator="andy_cooks")
    add_video(admin_client, settings, "b", 10, tags=["pasta"], creator="andy_cooks")
    add_video(admin_client, settings, "c", 10, tags=["pasta_100%"], creator="someone")
    tags = user_client.get("/api/v1/tags").json()
    assert [(t["name"], t["video_count"]) for t in tags] == [
        ("pasta", 2),
        ("pasta_100%", 1),
        ("pie", 1),
    ]
    assert [t["name"] for t in user_client.get("/api/v1/tags", params={"q": "#PIE"}).json()] == [
        "pie"
    ]
    assert [t["name"] for t in user_client.get("/api/v1/tags", params={"q": "100%"}).json()] == [
        "pasta_100%"
    ]
    creators = user_client.get("/api/v1/creators", params={"q": "ANDY"}).json()
    assert [(c["handle"], c["video_count"]) for c in creators] == [("andy_cooks", 2)]


def test_search_follows_visibility(
    admin_client: TestClient, new_client, settings: Settings
) -> None:
    add_video(admin_client, settings, "a", 10, tags=["pasta"])
    bob = create_user(admin_client, "bob")
    admin_client.put(
        f"/api/v1/admin/visibility/users/{bob['id']}",
        json={"mode": "only", "source_ids": []},
        headers=csrf(admin_client),
    )
    c = new_client()
    assert login(c, "bob", USER_PASSWORD).status_code == 200
    assert c.get("/api/v1/tags").json() == []
    assert c.get("/api/v1/creators").json() == []
