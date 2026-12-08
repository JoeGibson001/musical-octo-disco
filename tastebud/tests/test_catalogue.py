"""Advanced admin: videos (re-tag, hide, delete), tags and creators (user likes, sort, merge)."""

from __future__ import annotations

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.config import Settings
from app.models import Creator, HiddenEntity, MoodRule, ObsessionCount, Tag, User, Video
from app.services.catalogue import similar_key
from app.services.importer_client import ImporterClient
from tests.conftest import csrf
from tests.test_feed import add_video, ids
from tests.test_library import entity_id
from tests.test_verdicts import scores, verdict

ADMIN = "/api/v1/admin"


@pytest.fixture
def importer_calls(app: FastAPI) -> list[httpx.Request]:
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        if "fail" in request.url.path:
            return httpx.Response(500, text="boom")
        return httpx.Response(200, json={"removed": ["videos/x.mp4"]})

    app.state.importer = ImporterClient(
        "http://importer", "importer-api-test-token", transport=httpx.MockTransport(handler)
    )
    return calls


@pytest.fixture
def library(admin_client: TestClient, settings: Settings) -> dict[str, int]:
    return {
        "pasta": add_video(admin_client, settings, "pasta1", 100, tags=["pasta", "Pastas"]),
        "curry": add_video(admin_client, settings, "curry1", 50, tags=["curry"], creator="sam"),
        "pie": add_video(admin_client, settings, "pie1", 10, tags=["pie", "pasta"], creator="sam"),
    }


# --- videos ------------------------------------------------------------------------------


def test_video_list_counts_user_likes_and_sorts(
    admin_client: TestClient, user_client: TestClient, library: dict[str, int]
) -> None:
    verdict(user_client, library["curry"], "like")
    verdict(admin_client, library["curry"], "like")
    verdict(user_client, library["pie"], "dislike")

    page = admin_client.get(f"{ADMIN}/videos", params={"sort": "likes"}).json()
    assert page["total"] == 3
    first = page["items"][0]
    assert (first["id"], first["user_likes"], first["user_dislikes"]) == (library["curry"], 2, 0)
    assert first["creator_name"] == "Sam" and first["source_name"] == "YouTube"
    assert ids_of(admin_client, sort="dislikes")[0] == library["pie"]
    assert ids_of(admin_client, sort="views") == [
        library["pasta"],
        library["curry"],
        library["pie"],
    ]
    assert ids_of(admin_client, sort="views", order="asc")[0] == library["pie"]

    tag = entity_id(admin_client.app, Tag, "pasta")
    assert set(ids_of(admin_client, tag_id=tag)) == {library["pasta"], library["pie"]}
    creator = entity_id(admin_client.app, Creator, "sam")
    assert set(ids_of(admin_client, creator_id=creator)) == {library["curry"], library["pie"]}
    assert ids_of(admin_client, q="curry1") == [library["curry"]]
    two = admin_client.get(f"{ADMIN}/videos", params={"limit": 2, "offset": 2}).json()
    assert two["total"] == 3 and len(two["items"]) == 1
    assert admin_client.get(f"{ADMIN}/videos", params={"sort": "bogus"}).status_code == 400


def ids_of(client: TestClient, **params: object) -> list[int]:
    return [v["id"] for v in client.get(f"{ADMIN}/videos", params=params).json()["items"]]


def test_retag_moves_users_tag_scores(
    app: FastAPI, admin_client: TestClient, user_client: TestClient, library: dict[str, int]
) -> None:
    verdict(user_client, library["pasta"], "like")
    assert scores(app, "alice")[("tag", "pasta")] == (1, 0)

    response = admin_client.patch(
        f"{ADMIN}/videos/{library['pasta']}",
        json={"title": "  Better   title ", "tags": ["#Carbonara", "pasta", "carbonara"]},
        headers=csrf(admin_client),
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["title"] == "Better title"
    assert [t["name"] for t in body["tags"]] == ["carbonara", "pasta"]
    assert body["user_likes"] == 1
    taste = scores(app, "alice")
    assert taste[("tag", "carbonara")] == (1, 0)
    assert ("tag", "pastas") not in taste  # the tag the video lost


def test_hide_and_unhide_a_video(admin_client: TestClient, library: dict[str, int]) -> None:
    h = csrf(admin_client)
    hidden = admin_client.patch(
        f"{ADMIN}/videos/{library['pie']}", json={"status": "hidden"}, headers=h
    )
    assert hidden.json()["status"] == "hidden"
    assert library["pie"] not in ids(admin_client.get("/api/v1/feed"))
    admin_client.patch(f"{ADMIN}/videos/{library['pie']}", json={"status": "ready"}, headers=h)
    assert library["pie"] in ids(admin_client.get("/api/v1/feed"))
    bad = admin_client.patch(
        f"{ADMIN}/videos/{library['pie']}", json={"status": "missing"}, headers=h
    )
    assert bad.status_code == 422
    empty = admin_client.patch(f"{ADMIN}/videos/{library['pie']}", json={"title": " "}, headers=h)
    assert empty.status_code == 400


def test_delete_a_video(
    app: FastAPI,
    admin_client: TestClient,
    user_client: TestClient,
    library: dict[str, int],
    importer_calls: list[httpx.Request],
) -> None:
    verdict(user_client, library["curry"], "like")
    response = admin_client.delete(f"{ADMIN}/videos/{library['curry']}", headers=csrf(admin_client))
    assert response.status_code == 204
    assert importer_calls[-1].method == "DELETE"
    assert importer_calls[-1].url.path == "/api/videos/youtube/curry1"
    with app.state.sessionmaker() as db:
        assert db.get(Video, library["curry"]) is None
    taste = scores(app, "alice")
    assert ("tag", "curry") not in taste and ("creator", "Sam") not in taste
    missing = admin_client.delete(f"{ADMIN}/videos/{library['curry']}", headers=csrf(admin_client))
    assert missing.status_code == 404


def test_delete_keeps_the_video_if_the_importer_fails(
    app: FastAPI, admin_client: TestClient, settings: Settings, importer_calls: list[httpx.Request]
) -> None:
    vid = add_video(admin_client, settings, "fail1", 5)
    response = admin_client.delete(f"{ADMIN}/videos/{vid}", headers=csrf(admin_client))
    assert response.status_code == 502
    assert "Nothing was deleted" in response.json()["detail"]
    with app.state.sessionmaker() as db:
        assert db.get(Video, vid) is not None


# --- tags --------------------------------------------------------------------------------


def test_tag_list_counts_and_sorts(
    admin_client: TestClient, user_client: TestClient, library: dict[str, int]
) -> None:
    verdict(user_client, library["pie"], "like")
    verdict(admin_client, library["pie"], "like")
    verdict(user_client, library["curry"], "dislike")
    page = admin_client.get(f"{ADMIN}/tags").json()
    assert page["total"] == 4
    rows = {t["name"]: t for t in page["items"]}
    assert (rows["pasta"]["videos"], rows["pasta"]["user_likes"]) == (2, 2)
    assert (rows["curry"]["user_likes"], rows["curry"]["user_dislikes"]) == (0, 1)
    names = [t["name"] for t in page["items"]]
    assert names[:2] == ["pasta", "pie"]  # most user likes, then by name
    by_videos = admin_client.get(f"{ADMIN}/tags", params={"sort": "videos"}).json()["items"]
    assert by_videos[0]["name"] == "pasta"
    by_name = admin_client.get(f"{ADMIN}/tags", params={"sort": "name", "order": "asc"}).json()
    assert [t["name"] for t in by_name["items"]] == ["curry", "pasta", "pastas", "pie"]
    assert [
        t["name"] for t in admin_client.get(f"{ADMIN}/tags", params={"q": "PAST"}).json()["items"]
    ] == [
        "pasta",
        "pastas",
    ]


def test_similar_tags_and_merge(
    app: FastAPI, admin_client: TestClient, user_client: TestClient, library: dict[str, int]
) -> None:
    verdict(user_client, library["pasta"], "like")
    pasta = entity_id(app, Tag, "pasta")
    pastas = entity_id(app, Tag, "pastas")
    # The user hid "pastas" and has a mood with it.
    h = csrf(user_client)
    user_client.post(
        "/api/v1/moods",
        json={"name": "Carbs", "rules": [{"entity_type": "tag", "entity_id": pastas}]},
        headers=h,
    )
    user_client.put(f"/api/v1/hidden/tag/{pastas}", headers=h)

    groups = admin_client.get(f"{ADMIN}/tags/similar").json()
    assert [[t["name"] for t in g] for g in groups] == [["pasta", "pastas"]]

    response = admin_client.post(
        f"{ADMIN}/tags/merge",
        json={"target_id": pasta, "source_ids": [pastas]},
        headers=csrf(admin_client),
    )
    assert response.status_code == 200, response.text
    assert (response.json()["videos"], response.json()["user_likes"]) == (2, 1)
    with app.state.sessionmaker() as db:
        assert db.get(Tag, pastas) is None
        assert db.query(MoodRule).filter_by(entity_type="tag").one().entity_id == pasta
        assert db.query(HiddenEntity).filter_by(entity_type="tag").one().entity_id == pasta
    assert scores(app, "alice")[("tag", "pasta")] == (1, 0)
    assert admin_client.get(f"{ADMIN}/tags/similar").json() == []
    bad = admin_client.post(
        f"{ADMIN}/tags/merge",
        json={"target_id": pasta, "source_ids": [pasta]},
        headers=csrf(admin_client),
    )
    assert bad.status_code == 400


def test_rename_hide_and_delete_tags(
    app: FastAPI, admin_client: TestClient, library: dict[str, int]
) -> None:
    h = csrf(admin_client)
    curry = entity_id(app, Tag, "curry")
    clash = admin_client.patch(f"{ADMIN}/tags/{curry}", json={"name": "Pasta"}, headers=h)
    assert clash.status_code == 409
    assert "Merge" in clash.json()["detail"]
    renamed = admin_client.patch(f"{ADMIN}/tags/{curry}", json={"name": "#Thai Curry"}, headers=h)
    assert renamed.json()["name"] == "thai curry"
    hidden = admin_client.patch(f"{ADMIN}/tags/{curry}", json={"is_hidden": True}, headers=h)
    assert hidden.json()["is_hidden"] is True
    assert library["curry"] not in ids(admin_client.get("/api/v1/feed"))

    assert admin_client.delete(f"{ADMIN}/tags/{curry}", headers=h).status_code == 204
    with app.state.sessionmaker() as db:
        assert db.get(Tag, curry) is None
        assert db.get(Video, library["curry"]).tags == []
    assert admin_client.delete(f"{ADMIN}/tags/{curry}", headers=h).status_code == 404


def test_similar_key() -> None:
    assert similar_key("Chocolate Cake") == similar_key("chocolate-cakes") == "chocolatecake"
    assert similar_key("Jalapeño") == similar_key("jalapenos")
    assert similar_key("glass") == "glass"
    assert similar_key("bus") == "bus"


# --- creators ----------------------------------------------------------------------------


def test_creator_list_sort_and_merge(
    app: FastAPI,
    admin_client: TestClient,
    user_client: TestClient,
    settings: Settings,
    library: dict[str, int],
) -> None:
    other = add_video(admin_client, settings, "sam2", 5, tags=["soup"], creator="sam_cooks")
    verdict(user_client, library["curry"], "like")
    verdict(user_client, other, "dislike")
    page = admin_client.get(f"{ADMIN}/creators").json()
    rows = {c["handle"]: c for c in page["items"]}
    assert (rows["sam"]["videos"], rows["sam"]["user_likes"]) == (2, 1)
    assert rows["sam_cooks"]["user_dislikes"] == 1
    assert page["items"][0]["handle"] == "sam"
    by_videos = admin_client.get(f"{ADMIN}/creators", params={"sort": "videos"}).json()["items"]
    assert by_videos[0]["handle"] == "sam"
    assert [
        c["handle"]
        for c in admin_client.get(f"{ADMIN}/creators", params={"q": "cooks"}).json()["items"]
    ] == [
        "andy_cooks",
        "sam_cooks",
    ]

    sam = entity_id(app, Creator, "sam")
    sam_cooks = entity_id(app, Creator, "sam_cooks")
    merged = admin_client.post(
        f"{ADMIN}/creators/merge",
        json={"target_id": sam, "source_ids": [sam_cooks]},
        headers=csrf(admin_client),
    ).json()
    assert (merged["videos"], merged["user_likes"], merged["user_dislikes"]) == (3, 1, 1)
    assert scores(app, "alice")[("creator", "Sam")] == (1, 1)
    with app.state.sessionmaker() as db:
        assert db.get(Creator, sam_cooks) is None
        assert db.get(Video, other).creator_id == sam


def test_creators_list_obsessions(
    app: FastAPI, admin_client: TestClient, settings: Settings, library: dict[str, int]
) -> None:
    sam = entity_id(app, Creator, "sam")
    with app.state.sessionmaker() as db:
        users = [u.id for u in db.query(User)]
        db.add_all(ObsessionCount(user_id=u, creator_id=sam, times=2) for u in users)
        db.commit()
    page = admin_client.get(f"{ADMIN}/creators", params={"sort": "obsessions"}).json()
    assert (page["items"][0]["handle"], page["items"][0]["obsessions"]) == ("sam", 2 * len(users))
    assert page["items"][1]["obsessions"] == 0


def test_creators_on_different_sources_cannot_merge(
    app: FastAPI, admin_client: TestClient, settings: Settings
) -> None:
    add_video(admin_client, settings, "yt", 5, creator="chef")
    add_video(admin_client, settings, "vm", 5, creator="chef2", platform="vimeo")
    response = admin_client.post(
        f"{ADMIN}/creators/merge",
        json={
            "target_id": entity_id(app, Creator, "chef"),
            "source_ids": [entity_id(app, Creator, "chef2")],
        },
        headers=csrf(admin_client),
    )
    assert response.status_code == 400
    assert "same source" in response.json()["detail"]


def test_rename_and_hide_a_creator(
    app: FastAPI, admin_client: TestClient, library: dict[str, int]
) -> None:
    sam = entity_id(app, Creator, "sam")
    h = csrf(admin_client)
    out = admin_client.patch(
        f"{ADMIN}/creators/{sam}", json={"name": " Sam  the Cook ", "is_hidden": True}, headers=h
    ).json()
    assert (out["name"], out["is_hidden"]) == ("Sam the Cook", True)
    feed = ids(admin_client.get("/api/v1/feed"))
    assert library["curry"] not in feed and library["pasta"] in feed


# --- the page ----------------------------------------------------------------------------


def test_admin_page_is_for_admins(
    client: TestClient, admin_client: TestClient, user_client: TestClient
) -> None:
    guest = TestClient(client.app)
    assert guest.get("/admin", follow_redirects=False).status_code == 303
    assert user_client.get("/admin", follow_redirects=False).status_code == 303
    page = admin_client.get("/admin")
    assert page.status_code == 200
    assert "admin-page.js" in page.text
