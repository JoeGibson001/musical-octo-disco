"""Feed, video access, media files with range requests, and source visibility."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.config import Settings
from app.models import Creator, Source, Tag, User, Video, Visibility
from app.services import visibility
from app.services.feed import FeedError, parse_filter
from tests.conftest import USER_PASSWORD, create_user, csrf, login
from tests.test_media import AUTH, video_body

VIDEO_BYTES = bytes(range(256)) * 40  # 10 KB of known content


def add_video(
    client: TestClient,
    settings: Settings,
    external_id: str,
    views: int,
    *,
    platform: str = "youtube",
    tags: list[str] | None = None,
    creator: str = "andy_cooks",
    with_files: bool = True,
) -> int:
    body = video_body(
        external_id,
        platform=platform,
        original_url=f"https://www.{platform}.com/v/{external_id}",
        metrics={"view_count": views},
        tags=tags or ["pasta"],
        creator={"name": creator.title(), "handle": creator},
    )
    response = client.post("/internal/videos", json=body, headers=AUTH)
    assert response.status_code == 200, response.text
    if with_files:
        for rel, data in ((body["file_path"], VIDEO_BYTES), (body["thumb_path"], b"\xff\xd8jpg")):
            path = settings.media_dir / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
    return response.json()["id"]


def ids(response: Any) -> list[int]:
    assert response.status_code == 200, response.text
    return [item["id"] for item in response.json()["items"]]


def source_id(app: FastAPI, platform: str) -> int:
    with app.state.sessionmaker() as db:
        return db.scalar(select(Source.id).where(Source.platform == platform))


def set_guest(admin_client: TestClient, mode: str, source_ids: list[int]) -> None:
    response = admin_client.put(
        "/api/v1/admin/visibility/guest",
        json={"mode": mode, "source_ids": source_ids},
        headers=csrf(admin_client),
    )
    assert response.status_code == 200, response.text


# --- feed ---------------------------------------------------------------------


def test_feed_orders_by_popularity_then_views(
    app: FastAPI, admin_client: TestClient, settings: Settings
) -> None:
    low = add_video(admin_client, settings, "low", 10)
    high = add_video(admin_client, settings, "high", 1000)
    mid = add_video(admin_client, settings, "mid", 100)
    assert ids(admin_client.get("/api/v1/feed")) == [high, mid, low]

    with app.state.sessionmaker() as db:
        db.get(Video, low).popularity = 1.0
        db.get(Video, high).popularity = 0.0
        db.commit()
    assert ids(admin_client.get("/api/v1/feed")) == [low, mid, high]


def test_feed_pages(admin_client: TestClient, settings: Settings) -> None:
    created = [add_video(admin_client, settings, f"v{i}", 100 - i) for i in range(5)]
    seen: list[int] = []
    pages = []
    while True:
        params: dict[str, Any] = {"limit": 2, "exclude": ",".join(map(str, seen))}
        page = admin_client.get("/api/v1/feed", params=params).json()
        pages.append([v["id"] for v in page["items"]])
        seen += pages[-1]
        if page["next_cursor"] is None:
            break
    assert pages == [created[:2], created[2:4], created[4:]]


def test_bad_exclude_is_400(admin_client: TestClient) -> None:
    assert admin_client.get("/api/v1/feed", params={"exclude": "1,x"}).status_code == 400


def test_feed_item_shape(admin_client: TestClient, settings: Settings) -> None:
    vid = add_video(admin_client, settings, "abc", 5)
    item = admin_client.get("/api/v1/feed").json()["items"][0]
    assert item["id"] == vid
    assert item["video_url"] == f"/media/videos/{vid}"
    assert item["thumb_url"] == f"/media/thumbs/{vid}"
    assert item["creator"]["handle"] == "andy_cooks"
    assert item["source"]["name"] == "YouTube"
    assert item["tags"] == [{"id": item["tags"][0]["id"], "name": "pasta"}]
    assert item["metrics"]["view_count"] == 5
    assert "Recipe:\n" in item["description"]


def test_feed_filters(app: FastAPI, admin_client: TestClient, settings: Settings) -> None:
    a = add_video(admin_client, settings, "a", 3, tags=["pasta"])
    b = add_video(admin_client, settings, "b", 2, tags=["curry"], creator="other_cook")
    c = add_video(admin_client, settings, "c", 1, platform="tiktok", tags=["curry"])
    with app.state.sessionmaker() as db:
        curry = db.scalar(select(Tag.id).where(Tag.name == "curry"))
        other = db.scalar(select(Creator.id).where(Creator.handle == "other_cook"))

    tag_feed = admin_client.get("/api/v1/feed", params={"filter": f"tag:{curry}"})
    # c is the only (so most popular) video on its source; popularity is per source.
    assert ids(tag_feed) == [c, b]
    assert tag_feed.json()["title"] == "#curry"
    assert tag_feed.json()["filter"] == f"tag:{curry}"
    creator_feed = admin_client.get("/api/v1/feed", params={"filter": f"creator:{other}"})
    assert ids(creator_feed) == [b]
    assert creator_feed.json()["title"] == "Other_Cook"
    yt = source_id(app, "youtube")
    assert ids(admin_client.get("/api/v1/feed", params={"filter": f"source:{yt}"})) == [a, b]


def test_hidden_creators_tags_and_videos_are_left_out(
    app: FastAPI, admin_client: TestClient, settings: Settings
) -> None:
    keep = add_video(admin_client, settings, "keep", 4, tags=["pasta"])
    add_video(admin_client, settings, "badtag", 3, tags=["pasta", "spam"])
    add_video(admin_client, settings, "badcreator", 2, creator="spammer")
    gone = add_video(admin_client, settings, "gone", 1)
    with app.state.sessionmaker() as db:
        db.scalar(select(Tag).where(Tag.name == "spam")).is_hidden = True
        db.scalar(select(Creator).where(Creator.handle == "spammer")).is_hidden = True
        db.get(Video, gone).status = "missing"
        db.commit()
    assert ids(admin_client.get("/api/v1/feed")) == [keep]


@pytest.mark.parametrize(
    "raw", ["bogus", "tag:", "tag:x", "playlist:1", "creator:-1", "history:1", "mood:1234567890"]
)
def test_bad_filters(raw: str) -> None:
    with pytest.raises(FeedError):
        parse_filter(raw)


def test_bad_filter_and_cursor_are_400(admin_client: TestClient) -> None:
    assert admin_client.get("/api/v1/feed", params={"filter": "nope"}).status_code == 400
    bad_cursor = {"filter": "source:1", "cursor": "-5"}
    assert admin_client.get("/api/v1/feed", params=bad_cursor).status_code == 400


# --- visibility -----------------------------------------------------------------


def test_guests_see_nothing_by_default(admin_client: TestClient, settings: Settings) -> None:
    vid = add_video(admin_client, settings, "v1", 1)
    guest = TestClient(admin_client.app)
    assert ids(guest.get("/api/v1/feed")) == []
    assert guest.get(f"/api/v1/videos/{vid}").status_code == 404
    assert guest.get(f"/media/videos/{vid}").status_code == 404
    assert guest.get(f"/media/thumbs/{vid}").status_code == 404


def test_guest_only_mode(app: FastAPI, admin_client: TestClient, settings: Settings) -> None:
    yt_video = add_video(admin_client, settings, "y", 2)
    tt_video = add_video(admin_client, settings, "t", 1, platform="tiktok")
    set_guest(admin_client, "only", [source_id(app, "youtube")])
    guest = TestClient(app)
    assert ids(guest.get("/api/v1/feed")) == [yt_video]
    assert guest.get(f"/media/videos/{yt_video}").status_code == 200
    assert guest.get(f"/media/videos/{tt_video}").status_code == 404
    # A source added later stays hidden under 'only'.
    add_video(admin_client, settings, "n", 5, platform="vimeo")
    assert ids(guest.get("/api/v1/feed")) == [yt_video]


def test_users_see_everything_by_default_and_new_sources(
    admin_client: TestClient, user_client: TestClient, settings: Settings
) -> None:
    a = add_video(admin_client, settings, "a", 2)
    b = add_video(admin_client, settings, "b", 1, platform="tiktok")
    assert ids(user_client.get("/api/v1/feed")) == [a, b]
    c = add_video(admin_client, settings, "c", 0, platform="vimeo")
    assert ids(user_client.get("/api/v1/feed")) == [a, b, c]


def test_user_all_except_mode(
    app: FastAPI, admin_client: TestClient, user_client: TestClient, settings: Settings
) -> None:
    a = add_video(admin_client, settings, "a", 2)
    b = add_video(admin_client, settings, "b", 1, platform="tiktok")
    alice = user_client.get("/api/v1/auth/me").json()["user"]["id"]
    response = admin_client.put(
        f"/api/v1/admin/visibility/users/{alice}",
        json={"mode": "all_except", "source_ids": [source_id(app, "tiktok")]},
        headers=csrf(admin_client),
    )
    assert response.status_code == 200
    assert response.json()["source_ids"] == [source_id(app, "tiktok")]
    assert ids(user_client.get("/api/v1/feed")) == [a]
    assert user_client.get(f"/api/v1/videos/{b}").status_code == 404
    # A source added later is visible under 'all_except'.
    c = add_video(admin_client, settings, "c", 0, platform="vimeo")
    assert ids(user_client.get("/api/v1/feed")) == [a, c]


def test_admin_own_visibility_applies_to_feed_not_to_direct_access(
    app: FastAPI, admin_client: TestClient, settings: Settings
) -> None:
    vid = add_video(admin_client, settings, "a", 1)
    admin_id = admin_client.get("/api/v1/auth/me").json()["user"]["id"]
    admin_client.put(
        f"/api/v1/admin/visibility/users/{admin_id}",
        json={"mode": "only", "source_ids": []},
        headers=csrf(admin_client),
    )
    assert ids(admin_client.get("/api/v1/feed")) == []
    assert admin_client.get(f"/api/v1/videos/{vid}").status_code == 200
    assert admin_client.get(f"/media/videos/{vid}").status_code == 200


def test_visibility_list_and_validation(
    app: FastAPI, admin_client: TestClient, user_client: TestClient
) -> None:
    rows = admin_client.get("/api/v1/admin/visibility").json()
    assert rows[0] == {
        "subject": "guest",
        "user_id": None,
        "username": None,
        "mode": "only",
        "source_ids": [],
        "videos": True,
        "can_edit": True,
    }
    assert rows[1]["subject"] == "new_users" and rows[1]["mode"] == "all"
    assert {r["username"]: r["mode"] for r in rows[2:]} == {"admin": "all", "alice": "all"}
    bad = admin_client.put(
        "/api/v1/admin/visibility/guest",
        json={"mode": "only", "source_ids": [9999]},
        headers=csrf(admin_client),
    )
    assert bad.status_code == 400
    assert (
        admin_client.put(
            "/api/v1/admin/visibility/guest", json={"mode": "some"}, headers=csrf(admin_client)
        ).status_code
        == 422
    )
    assert (
        admin_client.put(
            "/api/v1/admin/visibility/users/999", json={"mode": "all"}, headers=csrf(admin_client)
        ).status_code
        == 404
    )


def test_rule_modes() -> None:
    every = visibility.Rule("all")
    assert every.allows(1) and every.allows(99)
    except_two = visibility.Rule("all_except", frozenset({2}))
    assert except_two.allows(1) and not except_two.allows(2) and except_two.allows(99)
    only_two = visibility.Rule("only", frozenset({2}))
    assert not only_two.allows(1) and only_two.allows(2) and not only_two.allows(99)
    assert not visibility.DEFAULT_GUEST_RULE.allows(1)
    assert visibility.DEFAULT_USER_RULE.allows(1)


def test_visibility_row_removed_with_user(
    app: FastAPI, admin_client: TestClient, new_client: Callable[[], TestClient]
) -> None:
    bob = create_user(admin_client, "bob")
    with app.state.sessionmaker() as db:
        user = db.get(User, bob["id"])
        visibility.set_rule(db, user, "only", [])
        db.delete(user)
        db.commit()
        assert db.scalar(select(Visibility)) is None


# --- media files ----------------------------------------------------------------


def test_video_range_requests(admin_client: TestClient, settings: Settings) -> None:
    vid = add_video(admin_client, settings, "r", 1)
    full = admin_client.get(f"/media/videos/{vid}")
    assert full.status_code == 200
    assert full.content == VIDEO_BYTES
    assert full.headers["content-type"] == "video/mp4"
    assert full.headers["accept-ranges"] == "bytes"
    assert full.headers["cache-control"].startswith("private")

    part = admin_client.get(f"/media/videos/{vid}", headers={"Range": "bytes=100-199"})
    assert part.status_code == 206
    assert part.content == VIDEO_BYTES[100:200]
    assert part.headers["content-range"] == f"bytes 100-199/{len(VIDEO_BYTES)}"

    tail = admin_client.get(f"/media/videos/{vid}", headers={"Range": "bytes=-10"})
    assert tail.status_code == 206
    assert tail.content == VIDEO_BYTES[-10:]

    thumb = admin_client.get(f"/media/thumbs/{vid}")
    assert thumb.status_code == 200
    assert thumb.headers["content-type"] == "image/jpeg"


def test_missing_files_are_404(admin_client: TestClient, settings: Settings) -> None:
    vid = add_video(admin_client, settings, "nofile", 1, with_files=False)
    assert admin_client.get(f"/media/videos/{vid}").status_code == 404
    assert admin_client.get(f"/media/thumbs/{vid}").status_code == 404
    assert admin_client.get("/media/videos/99999").status_code == 404


def test_logged_out_user_loses_access(
    app: FastAPI, admin_client: TestClient, new_client: Callable[[], TestClient], settings: Settings
) -> None:
    vid = add_video(admin_client, settings, "a", 1)
    create_user(admin_client, "carol")
    carol = new_client()
    assert login(carol, "carol", USER_PASSWORD).status_code == 200
    assert carol.get(f"/media/videos/{vid}").status_code == 200
    carol.post("/api/v1/auth/logout", headers=csrf(carol))
    assert carol.get(f"/media/videos/{vid}").status_code == 404


# --- PWA ------------------------------------------------------------------------


def test_service_worker_and_manifest(client: TestClient, settings: Settings) -> None:
    sw = client.get("/sw.js")
    assert sw.status_code == 200
    assert "javascript" in sw.headers["content-type"]
    assert settings.version in sw.text
    assert "__VERSION__" not in sw.text
    manifest = client.get("/manifest.webmanifest")
    assert manifest.status_code == 200
    data = manifest.json()
    assert data["display"] == "standalone"
    assert data["orientation"] == "portrait"
    for icon in data["icons"]:
        assert client.get(icon["src"]).status_code == 200


def test_static_files_revalidate(client: TestClient) -> None:
    response = client.get("/static/js/player.js")
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-cache"
    etag = response.headers["etag"]
    assert client.get("/static/js/player.js", headers={"If-None-Match": etag}).status_code == 304


def test_service_worker_shell_files_exist(client: TestClient) -> None:
    import re

    source = client.get("/sw.js").text
    shell = re.search(r"const SHELL = \[(.*?)\];", source, re.S).group(1)
    for path in re.findall(r'"([^"]+)"', shell):
        assert client.get(path).status_code == 200, path
