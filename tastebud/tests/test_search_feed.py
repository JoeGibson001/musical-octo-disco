"""Search feeds ('search:c12,t3,t5'): a creator and/or tags, every one of them on the
video or recipe, only unwatched (unjudged) ones unless it ends ',all'. Plus the
defaults for new moods (only new) and collections (shuffle)."""

from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.config import Settings
from app.models import Creator, Tag
from app.services import feed
from tests.conftest import csrf
from tests.test_feed import add_video, ids, set_guest, source_id
from tests.test_recipes import add_recipe, verdict


def tag_id(app: FastAPI, name: str) -> int:
    with app.state.sessionmaker() as db:
        return db.scalar(select(Tag.id).where(Tag.name == name))


def creator_id(app: FastAPI, handle: str) -> int:
    with app.state.sessionmaker() as db:
        return db.scalar(select(Creator.id).where(Creator.handle == handle))


def judge(client: TestClient, video_id: int, value: str) -> None:
    url = f"/api/v1/videos/{video_id}/verdict"
    response = client.put(url, json={"value": value}, headers=csrf(client))
    assert response.status_code == 200, response.text


def test_parse_search_filter() -> None:
    flt = feed.parse_filter("search:c12,t3,t5,t3")
    assert flt == feed.FeedFilter("search", 12, (3, 5))
    assert str(flt) == "search:c12,t3,t5"
    assert str(feed.parse_filter("search:t4,all")) == "search:t4,all"
    for bad in ("search:", "search:all", "search:c1,c2", "search:x1", "search:t0", "search:t"):
        with pytest.raises(feed.FeedError):
            feed.parse_filter(bad)
    with pytest.raises(feed.FeedError):
        feed.parse_filter("search:" + ",".join(f"t{i}" for i in range(1, 12)))


def test_search_needs_every_tag_and_the_creator(
    app: FastAPI, admin_client: TestClient, settings: Settings
) -> None:
    both = add_video(admin_client, settings, "both", 1000, tags=["pasta", "chicken"])
    pasta = add_video(admin_client, settings, "pasta", 900, tags=["pasta"])
    other = add_video(
        admin_client, settings, "other", 800, tags=["pasta", "chicken"], creator="rita"
    )
    p, c = tag_id(app, "pasta"), tag_id(app, "chicken")
    andy = creator_id(app, "andy_cooks")

    def search(flt: str) -> list[int]:
        return ids(admin_client.get(f"/api/v1/feed?filter=search:{flt}"))

    assert search(f"t{p}") == [both, pasta, other]
    assert search(f"t{p},t{c}") == [both, other]
    assert search(f"c{andy},t{p},t{c}") == [both]
    assert search(f"c{andy}") == [both, pasta]
    body = admin_client.get(f"/api/v1/feed?filter=search:c{andy},t{p},t{c}").json()
    assert body["filter"] == f"search:c{andy},t{p},t{c}"
    assert body["title"] == "Andy_Cooks + #pasta + #chicken"
    assert body["new_only"] is True and body["sort"] == "popular"


def test_search_shows_only_unwatched_unless_all(
    app: FastAPI, admin_client: TestClient, settings: Settings
) -> None:
    seen = add_video(admin_client, settings, "seen", 1000)
    fresh = add_video(admin_client, settings, "fresh", 900)
    fresh2 = add_video(admin_client, settings, "fresh2", 800)
    judge(admin_client, seen, "like")
    p = tag_id(app, "pasta")
    assert ids(admin_client.get(f"/api/v1/feed?filter=search:t{p}")) == [fresh, fresh2]
    assert ids(admin_client.get(f"/api/v1/feed?filter=search:t{p},all")) == [seen, fresh, fresh2]
    # Only-new pages by exclusion, like the main feed.
    first = admin_client.get(f"/api/v1/feed?filter=search:t{p}&limit=1").json()
    assert first["next_cursor"] == "more"
    rest = admin_client.get(f"/api/v1/feed?filter=search:t{p}&limit=1&exclude={fresh}")
    assert ids(rest) == [fresh2]


def test_guest_search_leaves_out_what_they_sent(
    app: FastAPI, admin_client: TestClient, client: TestClient, settings: Settings
) -> None:
    a = add_video(admin_client, settings, "a", 1000)
    b = add_video(admin_client, settings, "b", 900)
    set_guest(admin_client, "only", [source_id(app, "youtube")])
    p = tag_id(app, "pasta")
    assert ids(client.get(f"/api/v1/feed?filter=search:t{p}")) == [a, b]
    assert ids(client.get(f"/api/v1/feed?filter=search:t{p}&exclude={a}")) == [b]


def test_search_names_only_what_you_can_see(
    app: FastAPI, admin_client: TestClient, user_client: TestClient, settings: Settings
) -> None:
    add_video(admin_client, settings, "v1", 1000, tags=["pasta"])
    add_video(admin_client, settings, "o1", 5, platform="vimeo", tags=["secret"], creator="other")
    alice = user_client.get("/api/v1/auth/me").json()["user"]["id"]
    response = admin_client.put(
        f"/api/v1/admin/visibility/users/{alice}",
        json={"mode": "only", "source_ids": [source_id(app, "youtube")]},
        headers=csrf(admin_client),
    )
    assert response.status_code == 200, response.text
    p, s = tag_id(app, "pasta"), tag_id(app, "secret")
    other = creator_id(app, "other")
    body = user_client.get(f"/api/v1/feed?filter=search:c{other},t{s}").json()
    assert body["items"] == [] and body["title"] is None
    assert user_client.get(f"/api/v1/feed?filter=search:t{p},t{s}").json()["title"] == "#pasta"


def test_recipe_search(app: FastAPI, admin_client: TestClient, settings: Settings) -> None:
    both = add_recipe(admin_client, settings, "both", ingredient_tags=["potato", "mozzarella"])
    potato = add_recipe(admin_client, settings, "potato", ingredient_tags=["potato"])
    judged = add_recipe(admin_client, settings, "judged", ingredient_tags=["potato", "mozzarella"])
    assert verdict(admin_client, judged, "dislike").status_code == 200
    t1, t2 = tag_id(app, "potato"), tag_id(app, "mozzarella")

    def search(flt: str) -> set[int]:
        return set(ids(admin_client.get(f"/api/v1/recipes/feed?filter=search:{flt}")))

    assert search(f"t{t1}") == {both, potato}
    assert search(f"t{t1},t{t2}") == {both}
    assert search(f"t{t1},t{t2},all") == {both, judged}


def test_new_moods_show_only_new_and_collections_shuffle(admin_client: TestClient) -> None:
    h = csrf(admin_client)
    mood = admin_client.post("/api/v1/moods", json={"name": "Comfort"}, headers=h)
    assert mood.status_code == 201, mood.text
    assert mood.json()["new_only"] is True
    collection = admin_client.post("/api/v1/collections", json={"name": "Later"}, headers=h)
    assert collection.json()["feed_sort"] == "shuffle"
    body = admin_client.get(f"/api/v1/feed?filter=collection:{collection.json()['id']}").json()
    assert body["sort"] == "shuffle"
    built_in = admin_client.get("/api/v1/collections").json()
    assert {c["feed_sort"] for c in built_in} == {"shuffle"}
