"""Collection and mood feeds: stored sort orders and the only-new switch, for videos
and recipes."""

from __future__ import annotations

from datetime import UTC, datetime

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.config import Settings
from app.models import Recipe, Tag, Video
from app.services import feed
from tests.conftest import csrf
from tests.test_feed import add_video, ids
from tests.test_recipes import add_recipe, verdict


def set_published(app: FastAPI, model: type, item_id: int, year: int) -> None:
    with app.state.sessionmaker() as db:
        db.get(model, item_id).published_at = datetime(year, 1, 1, tzinfo=UTC)
        db.commit()


def new_collection(client: TestClient, name: str = "Weeknight") -> dict:
    response = client.post("/api/v1/collections", json={"name": name}, headers=csrf(client))
    assert response.status_code == 201, response.text
    return response.json()


def add_to(client: TestClient, collection_id: int, video_id: int) -> None:
    response = client.put(
        f"/api/v1/collections/{collection_id}/items/{video_id}", headers=csrf(client)
    )
    assert response.status_code == 200, response.text


def patch_collection(client: TestClient, collection_id: int, **body: object) -> dict:
    response = client.patch(f"/api/v1/collections/{collection_id}", json=body, headers=csrf(client))
    assert response.status_code == 200, response.text
    return response.json()


def videos(client: TestClient, query: str) -> list[int]:
    return ids(client.get(f"/api/v1/feed?{query}"))


def test_collection_sorts(app: FastAPI, admin_client: TestClient, settings: Settings) -> None:
    old = add_video(admin_client, settings, "old", 100)
    big = add_video(admin_client, settings, "big", 1_000_000)
    mid = add_video(admin_client, settings, "mid", 10_000)
    set_published(app, Video, old, 2020)
    set_published(app, Video, big, 2022)
    set_published(app, Video, mid, 2024)
    c = new_collection(admin_client)
    for video_id in (big, old, mid):
        add_to(admin_client, c["id"], video_id)
    flt = f"filter=collection:{c['id']}"

    # Default: shuffled.
    assert c["feed_sort"] == "shuffle" and c["new_only"] is False
    body = admin_client.get(f"/api/v1/feed?{flt}").json()
    assert body["sort"] == "shuffle" and body["new_only"] is False
    # Recently added first.
    assert patch_collection(admin_client, c["id"], feed_sort="added")["feed_sort"] == "added"
    assert videos(admin_client, flt) == [mid, old, big]

    assert patch_collection(admin_client, c["id"], feed_sort="popular")["feed_sort"] == "popular"
    assert videos(admin_client, flt)[0] == big
    patch_collection(admin_client, c["id"], feed_sort="newest")
    assert videos(admin_client, flt) == [mid, big, old]
    patch_collection(admin_client, c["id"], feed_sort="oldest")
    assert videos(admin_client, flt) == [old, big, mid]
    # A request can override the stored sort.
    assert videos(admin_client, f"{flt}&sort=newest") == [mid, big, old]
    assert admin_client.get(f"/api/v1/feed?{flt}&sort=sideways").status_code == 400

    # Shuffle: every item once, the same order for the same seed, paging included.
    patch_collection(admin_client, c["id"], feed_sort="shuffle")
    first = videos(admin_client, f"{flt}&seed=42")
    assert sorted(first) == sorted([old, big, mid])
    assert videos(admin_client, f"{flt}&seed=42") == first
    paged = videos(admin_client, f"{flt}&seed=42&limit=2") + videos(
        admin_client, f"{flt}&seed=42&limit=2&cursor=2"
    )
    assert paged == first
    orders = {tuple(videos(admin_client, f"{flt}&seed={s}")) for s in range(1, 30)}
    assert len(orders) > 1

    response = admin_client.patch(
        f"/api/v1/collections/{c['id']}", json={"feed_sort": "sideways"}, headers=csrf(admin_client)
    )
    assert response.status_code == 422


def test_only_new_videos(app: FastAPI, admin_client: TestClient, settings: Settings) -> None:
    liked = add_video(admin_client, settings, "liked", 1_000_000)
    seen = add_video(admin_client, settings, "seen", 100_000)
    fresh = add_video(admin_client, settings, "fresh", 10_000)
    fresh2 = add_video(admin_client, settings, "fresh2", 1_000)
    c = new_collection(admin_client)
    for video_id in (liked, seen, fresh, fresh2):
        add_to(admin_client, c["id"], video_id)
    admin_client.put(
        f"/api/v1/videos/{liked}/verdict", json={"value": "like"}, headers=csrf(admin_client)
    )
    admin_client.post(
        f"/api/v1/videos/{seen}/view",
        json={"watched_s": 10, "completed": False},
        headers=csrf(admin_client),
    )
    flt = f"filter=collection:{c['id']}"
    patch_collection(admin_client, c["id"], feed_sort="popular")
    assert videos(admin_client, flt) == [liked, seen, fresh, fresh2]

    assert patch_collection(admin_client, c["id"], new_only=True)["new_only"] is True
    body = admin_client.get(f"/api/v1/feed?{flt}&limit=1").json()
    assert [v["id"] for v in body["items"]] == [fresh]
    # Only-new pages by exclusion, so watching one meanwhile can't skip another.
    assert body["next_cursor"] == feed.MORE
    assert videos(admin_client, f"{flt}&exclude={fresh}") == [fresh2]
    # The request can turn it off for one visit.
    assert videos(admin_client, f"{flt}&new_only=false") == [liked, seen, fresh, fresh2]


def test_mood_sorts_and_only_new(
    app: FastAPI, admin_client: TestClient, settings: Settings
) -> None:
    big = add_video(admin_client, settings, "big", 1_000_000, tags=["curry"])
    small = add_video(admin_client, settings, "small", 1_000, tags=["curry"])
    set_published(app, Video, big, 2020)
    set_published(app, Video, small, 2025)
    with app.state.sessionmaker() as db:
        curry = db.scalar(select(Tag.id).where(Tag.name == "curry"))
    response = admin_client.post(
        "/api/v1/moods",
        json={
            "name": "Comfort",
            "rules": [{"entity_type": "tag", "entity_id": curry}],
            "feed_sort": "newest",
        },
        headers=csrf(admin_client),
    )
    assert response.status_code == 201, response.text
    mood = response.json()
    # Only new ones by default.
    assert mood["feed_sort"] == "newest" and mood["new_only"] is True
    url = f"/api/v1/moods/{mood['id']}"
    admin_client.patch(url, json={"new_only": False}, headers=csrf(admin_client))
    flt = f"filter=mood:{mood['id']}"
    assert videos(admin_client, flt) == [small, big]

    patched = admin_client.patch(url, json={"feed_sort": "popular"}, headers=csrf(admin_client))
    assert patched.json()["feed_sort"] == "popular"
    assert videos(admin_client, flt) == [big, small]
    # Moods have no "date added".
    bad = admin_client.patch(url, json={"feed_sort": "added"}, headers=csrf(admin_client))
    assert bad.status_code == 400
    # An added sort asked for in the request falls back to popular.
    assert videos(admin_client, f"{flt}&sort=added") == [big, small]

    admin_client.patch(url, json={"new_only": True}, headers=csrf(admin_client))
    admin_client.put(
        f"/api/v1/videos/{big}/verdict", json={"value": "dislike"}, headers=csrf(admin_client)
    )
    assert videos(admin_client, flt) == [small]


def test_recipe_collection_sorts_and_only_new(
    app: FastAPI, admin_client: TestClient, settings: Settings
) -> None:
    top = add_recipe(admin_client, settings, "top")
    low = add_recipe(admin_client, settings, "low", metrics={"rating_value": 4, "rating_count": 3})
    set_published(app, Recipe, top, 2020)
    set_published(app, Recipe, low, 2025)
    c = new_collection(admin_client)
    for rid in (top, low):
        response = admin_client.put(
            f"/api/v1/recipes/{rid}/collections/{c['id']}", headers=csrf(admin_client)
        )
        assert response.status_code == 200, response.text
    url = f"/api/v1/recipes/feed?filter=collection:{c['id']}"
    assert ids(admin_client.get(url)) == [low, top]  # recently added
    patch_collection(admin_client, c["id"], feed_sort="popular")
    assert ids(admin_client.get(url)) == [top, low]
    patch_collection(admin_client, c["id"], feed_sort="oldest")
    assert ids(admin_client.get(url)) == [top, low]
    body = admin_client.get(url).json()
    assert body["sort"] == "oldest" and body["new_only"] is False

    verdict(admin_client, top, "like")
    patch_collection(admin_client, c["id"], new_only=True)
    body = admin_client.get(url).json()
    assert [r["id"] for r in body["items"]] == [low]
    assert body["new_only"] is True
    assert ids(admin_client.get(f"{url}&exclude={low}")) == []


def test_someone_elses_collection_is_not_found(
    app: FastAPI, admin_client: TestClient, user_client: TestClient
) -> None:
    c = new_collection(admin_client)
    assert user_client.get(f"/api/v1/feed?filter=collection:{c['id']}").status_code == 404
    assert user_client.get(f"/api/v1/recipes/feed?filter=collection:{c['id']}").status_code == 404
