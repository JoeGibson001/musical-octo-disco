"""A creator's page (GET /creators/{id}) and their feed newest first: only for creators the
viewer may see, and nothing on it they couldn't otherwise reach."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.config import Settings
from app.models import Creator, Follow, Video
from tests.conftest import USER_PASSWORD, create_user, csrf, login
from tests.test_feed import add_video, ids, set_guest, source_id
from tests.test_obsession import creator_of, importer  # noqa: F401 (fixture)


def _page(client: TestClient, creator_id: int) -> Any:
    return client.get(f"/api/v1/creators/{creator_id}")


def _set_visibility(admin_client: TestClient, user_id: int, **body: Any) -> None:
    response = admin_client.put(
        f"/api/v1/admin/visibility/users/{user_id}", json=body, headers=csrf(admin_client)
    )
    assert response.status_code == 200, response.text


def _me(client: TestClient) -> int:
    return client.get("/api/v1/auth/me").json()["user"]["id"]


def _published(app: FastAPI, video_id: int, when: datetime) -> None:
    with app.state.sessionmaker() as db:
        video = db.get(Video, video_id)
        assert video is not None
        video.published_at = when
        db.commit()


def test_page_says_who_and_counts_what_you_can_see(
    app: FastAPI, admin_client: TestClient, user_client: TestClient, settings: Settings
) -> None:
    a = add_video(admin_client, settings, "a", 10)
    add_video(admin_client, settings, "b", 20)
    gone = add_video(admin_client, settings, "c", 30)
    with app.state.sessionmaker() as db:
        db.get(Video, gone).status = "hidden"
        db.commit()
    andy = creator_of(admin_client, a)
    response = _page(user_client, andy)
    assert response.status_code == 200, response.text
    page = response.json()
    assert page["name"] == "Andy_Cooks"
    assert page["video_count"] == 2  # not the hidden one
    assert page["avatar_url"] == f"/media/avatars/{andy}"
    assert page["can_fetch"] is True
    # Standard users can't follow, and nothing links to the site.
    assert page["can_follow"] is False and page["following"] is None
    assert "url" not in page and page["source"]["links"] is False


def test_requesters_see_whether_they_follow(
    app: FastAPI,
    admin_client: TestClient,
    new_client: Callable[[], TestClient],
    settings: Settings,
) -> None:
    andy = creator_of(admin_client, add_video(admin_client, settings, "a", 1))
    rita = create_user(admin_client, "rita", role="requester")
    client = new_client()
    assert login(client, "rita", USER_PASSWORD).status_code == 200
    page = _page(client, andy).json()
    assert page["can_follow"] is True and page["following"] is False
    with app.state.sessionmaker() as db:
        db.add(Follow(user_id=rita["id"], creator_id=andy))
        db.commit()
    assert _page(client, andy).json()["following"] is True


def test_no_page_for_creators_you_cant_see(
    app: FastAPI,
    admin_client: TestClient,
    user_client: TestClient,
    new_client: Callable[[], TestClient],
    settings: Settings,
) -> None:
    video = add_video(admin_client, settings, "a", 1)
    andy = creator_of(admin_client, video)
    alice = _me(user_client)
    assert _page(user_client, 999_999).status_code == 404
    # Guests see nothing until an admin allows a source; then the page, without fetch.
    guest = new_client()
    assert _page(guest, andy).status_code == 404
    set_guest(admin_client, "only", [source_id(app, "youtube")])
    page = _page(guest, andy).json()
    assert page["video_count"] == 1
    assert page["can_fetch"] is False and page["following"] is None
    # A source they can't see: 404, the same as a creator that doesn't exist.
    _set_visibility(admin_client, alice, mode="only", source_ids=[])
    assert _page(user_client, andy).status_code == 404
    assert ids(user_client.get(f"/api/v1/feed?filter=creator:{andy}&sort=newest")) == []
    # Videos off (recipes only): no video creators at all.
    _set_visibility(admin_client, alice, mode="all", source_ids=[], videos=False)
    assert _page(user_client, andy).status_code == 404
    _set_visibility(admin_client, alice, mode="all", source_ids=[])
    assert _page(user_client, andy).status_code == 200
    # A hidden creator: 404 for everyone, admins too (they have the admin page).
    with app.state.sessionmaker() as db:
        creator = db.get(Creator, andy)
        assert creator is not None
        creator.is_hidden = True
        db.commit()
    assert _page(user_client, andy).status_code == 404
    assert _page(guest, andy).status_code == 404
    assert _page(admin_client, andy).status_code == 404


def test_creator_feed_newest_first(
    app: FastAPI, admin_client: TestClient, user_client: TestClient, settings: Settings
) -> None:
    old = add_video(admin_client, settings, "old", 1000)
    new = add_video(admin_client, settings, "new", 1)
    mid = add_video(admin_client, settings, "mid", 10)
    undated = add_video(admin_client, settings, "undated", 5000)
    base = datetime(2026, 12, 1, tzinfo=UTC)
    _published(app, old, base - timedelta(days=30))
    _published(app, mid, base - timedelta(days=3))
    _published(app, new, base)
    with app.state.sessionmaker() as db:
        db.get(Video, undated).published_at = None
        db.commit()
    andy = creator_of(admin_client, old)
    url = f"/api/v1/feed?filter=creator:{andy}"
    assert ids(user_client.get(f"{url}&sort=newest")) == [new, mid, old, undated]
    # Paging keeps the order.
    first = user_client.get(f"{url}&sort=newest&limit=2").json()
    assert [i["id"] for i in first["items"]] == [new, mid]
    rest = user_client.get(f"{url}&sort=newest&limit=2&cursor={first['next_cursor']}")
    assert ids(rest) == [old, undated]
    # Without a sort it's still most popular first.
    assert ids(user_client.get(url))[0] == undated
    assert user_client.get(f"{url}&sort=sideways").status_code == 400


def test_fetch_polls_from_the_newest_video_you_can_see(
    app: FastAPI,
    admin_client: TestClient,
    user_client: TestClient,
    settings: Settings,
    importer: dict[str, Any],  # noqa: F811
) -> None:
    mine = add_video(admin_client, settings, "a", 1)
    add_video(admin_client, settings, "b", 1, platform="vimeo", creator="someone")
    alice = _me(user_client)
    _set_visibility(admin_client, alice, mode="only", source_ids=[source_id(app, "youtube")])
    andy = creator_of(admin_client, mine)
    response = user_client.post(f"/api/v1/creators/{andy}/fetch", headers=csrf(user_client))
    assert response.status_code == 200, response.text
    assert response.json()["after"] == mine
