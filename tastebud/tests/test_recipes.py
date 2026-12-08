"""Recipes (CLAUDE.md section 17): registration, the card feed, verdicts and scoring,
collections, thumbnails, admin and requests."""

from __future__ import annotations

import json
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.config import Settings
from app.models import Creator, Recipe, Score, Source, Tag, User, recipe_tags
from app.services import ranking, scoring
from app.services.importer_client import ImporterClient
from tests.conftest import USER_PASSWORD, create_user, csrf, login
from tests.test_feed import add_video, ids, set_guest
from tests.test_media import AUTH

SITE = "https://www.example-recipes.com"


def recipe_body(slug: str, **overrides: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "platform": "examplerecipes",
        "external_id": slug,
        "original_url": f"{SITE}/{slug}/",
        "title": f"Recipe {slug}",
        "description": "Crispy tops & soft potatoes.",
        "creator": {"name": "Nagi"},
        "thumb_path": f"thumbs/examplerecipes/{slug}.jpg",
        "metadata_path": f"metadata/examplerecipes/{slug}.json",
        "ingredients": ["3 kg potatoes", "250g mozzarella"],
        "ingredient_tags": ["potato", "mozzarella"],
        "courses": ["Side Dish"],
        "cuisines": ["Western"],
        "categories": ["christmas sides", "potato"],
        "prep_min": 60,
        "cook_min": 155,
        "total_min": 215,
        "servings": "15 - 20 people",
        "published_at": "2026-11-25T16:00:00+00:00",
        "metrics": {"rating_value": 4.9, "rating_count": 559, "comment_count": 1354},
    }
    body.update(overrides)
    return body


def add_recipe(
    client: TestClient, settings: Settings, slug: str, *, with_thumb: bool = True, **overrides: Any
) -> int:
    body = recipe_body(slug, **overrides)
    response = client.post("/internal/recipes", json=body, headers=AUTH)
    assert response.status_code == 200, response.text
    if with_thumb and body.get("thumb_path"):
        path = settings.media_dir / body["thumb_path"]
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"\xff\xd8jpg")
    return response.json()["id"]


def recipe_source_id(app: FastAPI) -> int:
    with app.state.sessionmaker() as db:
        return db.scalar(select(Source.id).where(Source.platform == "examplerecipes"))


def feed(client: TestClient, query: str = "") -> Any:
    return client.get(f"/api/v1/recipes/feed{query}")


def verdict(client: TestClient, recipe_id: int, value: str | None) -> Any:
    url = f"/api/v1/recipes/{recipe_id}/verdict"
    if value is None:
        return client.delete(url, headers=csrf(client))
    return client.put(url, json={"value": value}, headers=csrf(client))


def scores(app: FastAPI, username: str) -> dict[tuple[str, str], tuple[int, int]]:
    """(entity type, name) -> (likes, dislikes)."""
    with app.state.sessionmaker() as db:
        user_id = db.scalar(select(User.id).where(User.username == username))
        result = {}
        for row in db.scalars(select(Score).where(Score.user_id == user_id)):
            model = Creator if row.entity_type == "creator" else Tag
            name = db.get(model, row.entity_id).name
            result[(row.entity_type, name)] = (row.likes, row.dislikes)
    return result


# --- registration ------------------------------------------------------------------------


def test_register_creates_a_recipe_source_tags_and_author(
    app: FastAPI, admin_client: TestClient, settings: Settings
) -> None:
    rid = add_recipe(admin_client, settings, "gratin")
    with app.state.sessionmaker() as db:
        source = db.scalar(select(Source).where(Source.platform == "examplerecipes"))
        assert source.kind == "recipe"
        assert source.base_url == SITE
        recipe = db.get(Recipe, rid)
        assert recipe.creator.name == "Nagi"
        assert json.loads(recipe.ingredients) == ["3 kg potatoes", "250g mozzarella"]
        assert recipe.popularity == 1.0
        kinds = {
            db.get(Tag, tag_id).name: kind
            for tag_id, kind in db.execute(
                select(recipe_tags.c.tag_id, recipe_tags.c.kind).where(
                    recipe_tags.c.recipe_id == rid
                )
            )
        }
    # "potato" is both an ingredient and a site category: the ingredient wins.
    assert kinds == {
        "side dish": "course",
        "western": "cuisine",
        "potato": "ingredient",
        "mozzarella": "ingredient",
        "christmas sides": "category",
    }
    # Idempotent: the same recipe again updates it.
    again = admin_client.post(
        "/internal/recipes", json=recipe_body("gratin", title="Better"), headers=AUTH
    )
    assert again.json() == {"id": rid, "created": False}


def test_register_needs_the_token_and_safe_paths(client: TestClient) -> None:
    assert client.post("/internal/recipes", json=recipe_body("x")).status_code == 401
    bad = recipe_body("x", thumb_path="../etc/passwd")
    assert client.post("/internal/recipes", json=bad, headers=AUTH).status_code == 422


def test_recipe_on_an_existing_source_found_by_host(
    app: FastAPI, admin_client: TestClient, settings: Settings
) -> None:
    created = admin_client.post(
        "/api/v1/admin/sources",
        json={
            "name": "Example Recipes",
            "platform": "example",
            "base_url": SITE,
            "kind": "recipe",
        },
        headers=csrf(admin_client),
    )
    assert created.status_code == 201, created.text
    assert created.json()["kind"] == "recipe"
    rid = add_recipe(admin_client, settings, "soup", platform="examplerecipes_com")
    with app.state.sessionmaker() as db:
        assert db.get(Recipe, rid).source_id == created.json()["id"]


def test_metrics_refresh(app: FastAPI, admin_client: TestClient, settings: Settings) -> None:
    rid = add_recipe(admin_client, settings, "gratin")
    response = admin_client.post(
        "/internal/recipes/metrics",
        json={
            "items": [
                {"platform": "examplerecipes", "external_id": "gratin", "rating_count": 600},
                {"platform": "examplerecipes", "external_id": "nope", "rating_count": 1},
            ]
        },
        headers=AUTH,
    )
    assert response.json() == {"updated": 1, "missing": ["examplerecipes:nope"]}
    assert admin_client.get(f"/api/v1/recipes/{rid}").json()["rating_count"] == 600


# --- popularity --------------------------------------------------------------------------


NOW = datetime(2026, 12, 6, tzinfo=UTC)


def test_recipe_popularity() -> None:
    def raw(stars: float | None, ratings: int | None, comments: int | None, days: float) -> float:
        value = ranking.raw_recipe_popularity(
            stars, ratings, comments, NOW - timedelta(days=days), None, NOW
        )
        assert value is not None
        return value

    assert raw(4.9, 500, 1000, 400) > raw(4.9, 50, 100, 400)  # more ratings and comments
    assert raw(5.0, 500, 1000, 400) > raw(3.0, 500, 1000, 400)  # stars multiply
    assert raw(4.9, 100, 300, 30) > raw(4.9, 100, 300, 900)  # comments per day
    assert ranking.raw_recipe_popularity(4.0, None, None, NOW, None, NOW) is None


# --- the card feed -----------------------------------------------------------------------


def test_feed_by_popularity_and_judged_recipes_leave_it(
    admin_client: TestClient, settings: Settings
) -> None:
    low = add_recipe(admin_client, settings, "low", metrics={"rating_value": 4, "rating_count": 3})
    high = add_recipe(admin_client, settings, "high")
    assert ids(feed(admin_client)) == [high, low]
    item = feed(admin_client).json()["items"][0]
    assert item["ingredients"] == ["3 kg potatoes", "250g mozzarella"]
    assert item["thumb_url"] == f"/media/recipe-thumbs/{high}"
    assert item["original_url"] == f"{SITE}/high/"
    assert {t["name"]: t["kind"] for t in item["tags"]}["western"] == "cuisine"

    assert verdict(admin_client, high, "like").json() == {
        "recipe_id": high,
        "verdict": "like",
        "previous": None,
        "matches": [],
    }
    assert ids(feed(admin_client)) == [low]
    assert ids(feed(admin_client, "?filter=history")) == [high]
    # Undo puts it back.
    assert verdict(admin_client, high, None).json()["previous"] == "like"
    assert ids(feed(admin_client)) == [high, low]
    # Paging by exclusion.
    assert ids(feed(admin_client, f"?exclude={high}")) == [low]


def test_guests_see_recipes_only_when_allowed(
    app: FastAPI, admin_client: TestClient, client: TestClient, settings: Settings
) -> None:
    rid = add_recipe(admin_client, settings, "gratin")
    guest = TestClient(app)
    assert ids(feed(guest)) == []
    assert guest.get(f"/media/recipe-thumbs/{rid}").status_code == 404
    set_guest(admin_client, "only", [recipe_source_id(app)])
    assert ids(feed(guest)) == [rid]
    assert guest.get(f"/media/recipe-thumbs/{rid}").status_code == 200
    assert guest.put(
        f"/api/v1/recipes/{rid}/verdict", json={"value": "like"}, headers=csrf(guest)
    ).status_code in (401, 403)
    assert feed(guest, "?filter=history").status_code == 404


def test_links_off_hides_the_recipe_url(
    app: FastAPI, admin_client: TestClient, settings: Settings
) -> None:
    rid = add_recipe(admin_client, settings, "gratin")
    admin_client.patch(
        f"/api/v1/admin/sources/{recipe_source_id(app)}",
        json={"show_links": False},
        headers=csrf(admin_client),
    )
    item = admin_client.get(f"/api/v1/recipes/{rid}").json()
    assert item["original_url"] is None
    assert item["source"]["links"] is False


def test_filters(app: FastAPI, admin_client: TestClient, settings: Settings) -> None:
    gratin = add_recipe(admin_client, settings, "gratin")
    curry = add_recipe(
        admin_client,
        settings,
        "curry",
        creator={"name": "Someone Else"},
        ingredient_tags=["chicken"],
        courses=["Main"],
        cuisines=["Indian"],
        categories=[],
    )
    with app.state.sessionmaker() as db:
        chicken = db.scalar(select(Tag.id).where(Tag.name == "chicken"))
        nagi = db.scalar(select(Creator.id).where(Creator.name == "Nagi"))
    assert ids(feed(admin_client, f"?filter=tag:{chicken}")) == [curry]
    assert ids(feed(admin_client, f"?filter=creator:{nagi}")) == [gratin]
    response = feed(admin_client, f"?filter=tag:{chicken}")
    assert response.json()["title"] == "#chicken"

    mood = admin_client.post(
        "/api/v1/moods",
        json={"name": "Weeknight", "rules": [{"entity_type": "tag", "entity_id": chicken}]},
        headers=csrf(admin_client),
    ).json()
    assert ids(feed(admin_client, f"?filter=mood:{mood['id']}")) == [curry]

    verdict(admin_client, curry, "dislike")
    assert ids(feed(admin_client, "?filter=disliked")) == [curry]


def categories(client: TestClient) -> dict[tuple[str, str], int]:
    """(kind, name) -> count."""
    response = client.get("/api/v1/recipes/categories")
    assert response.status_code == 200, response.text
    return {(c["kind"], c["name"]): c["count"] for c in response.json()["items"]}


def test_category_picker(app: FastAPI, admin_client: TestClient, settings: Settings) -> None:
    gratin = add_recipe(admin_client, settings, "gratin")
    mash = add_recipe(
        admin_client, settings, "mash", metrics={"rating_value": 4, "rating_count": 3}
    )
    curry = add_recipe(
        admin_client,
        settings,
        "curry",
        ingredient_tags=["chicken"],
        courses=["Main"],
        cuisines=["Indian"],
        categories=["weeknight"],
    )
    found = categories(admin_client)
    assert found[("course", "side dish")] == 2
    assert found[("course", "main")] == 1
    assert found[("cuisine", "western")] == 2
    assert found[("ingredient", "chicken")] == 1
    assert found[("category", "weeknight")] == 1
    # Biggest first.
    counts = list(found.values())
    assert counts == sorted(counts, reverse=True)

    with app.state.sessionmaker() as db:
        side = db.scalar(select(Tag.id).where(Tag.name == "side dish"))
        main = db.scalar(select(Tag.id).where(Tag.name == "main"))
    # The category narrows the main feed: unjudged only, with paging by exclusion.
    body = feed(admin_client, f"?category={side}").json()
    assert [r["id"] for r in body["items"]] == [gratin, mash]
    assert body["title"] == "side dish"
    assert body["category"] == side
    assert body["filter"] is None
    assert ids(feed(admin_client, f"?category={side}&exclude={gratin}")) == [mash]
    assert ids(feed(admin_client, f"?category={main}")) == [curry]

    # Judging a recipe takes it out of the counts and the category's feed.
    verdict(admin_client, gratin, "like")
    assert categories(admin_client)[("course", "side dish")] == 1
    assert ids(feed(admin_client, f"?category={side}")) == [mash]
    verdict(admin_client, curry, "dislike")
    assert ("course", "main") not in categories(admin_client)
    assert ids(feed(admin_client, f"?category={main}")) == []

    # A hidden tag isn't offered; an unknown one is a 404.
    admin_client.patch(
        f"/api/v1/admin/tags/{side}", json={"is_hidden": True}, headers=csrf(admin_client)
    )
    assert ("course", "side dish") not in categories(admin_client)
    assert feed(admin_client, "?category=99999").status_code == 404


def test_guest_categories_follow_visibility(
    app: FastAPI, admin_client: TestClient, settings: Settings
) -> None:
    add_recipe(admin_client, settings, "gratin")
    guest = TestClient(app)
    assert categories(guest) == {}
    set_guest(admin_client, "only", [recipe_source_id(app)])
    assert categories(guest)[("course", "side dish")] == 1


# --- verdicts, scoring and collections ---------------------------------------------------


def test_like_and_dislike_scoring(
    app: FastAPI, admin_client: TestClient, settings: Settings
) -> None:
    rid = add_recipe(admin_client, settings, "gratin")
    verdict(admin_client, rid, "like")
    got = scores(app, "admin")
    assert got[("creator", "Nagi")] == (1, 0)
    for tag in ("side dish", "western", "potato", "mozzarella", "christmas sides"):
        assert got[("tag", tag)] == (1, 0)

    # A dislike: the author, plus a light dislike on the course and cuisine only.
    verdict(admin_client, rid, "dislike")
    got = scores(app, "admin")
    assert got[("creator", "Nagi")] == (0, 1)
    assert got[("tag", "side dish")] == (0, 1)
    assert got[("tag", "western")] == (0, 1)
    assert got[("tag", "potato")] == (0, 0)
    assert got[("tag", "mozzarella")] == (0, 0)

    verdict(admin_client, rid, None)
    assert all(v == (0, 0) for v in scores(app, "admin").values())


def test_recipe_likes_lean_the_video_feed(
    app: FastAPI, admin_client: TestClient, settings: Settings
) -> None:
    """Tags are shared, so liking potato recipes raises potato videos' preference."""
    add_video(admin_client, settings, "plain", 1000, tags=["salad"], creator="a")
    add_video(admin_client, settings, "potato", 900, tags=["potato"], creator="b")
    for slug in ("one", "two", "three", "four"):
        verdict(admin_client, add_recipe(admin_client, settings, slug), "like")
    with app.state.sessionmaker() as db:
        user_id = db.scalar(select(User.id).where(User.username == "admin"))
        taste = scoring.load_taste(db, user_id)
        salad, potato = (
            db.scalar(select(Tag.id).where(Tag.name == n)) for n in ("salad", "potato")
        )
    assert taste.video_preference(None, [potato]) > taste.video_preference(None, [salad])


def test_liked_favourites_and_custom_collections(
    app: FastAPI, admin_client: TestClient, settings: Settings
) -> None:
    rid = add_recipe(admin_client, settings, "gratin")
    h = csrf(admin_client)
    verdict(admin_client, rid, "like")
    lists = {c["kind"]: c for c in admin_client.get("/api/v1/collections").json()}
    liked = lists["liked"]
    assert liked["recipe_count"] == 1
    assert liked["count"] == 0
    assert liked["cover_url"] == f"/media/recipe-thumbs/{rid}"
    assert ids(feed(admin_client, f"?filter=collection:{liked['id']}")) == [rid]

    assert admin_client.put(f"/api/v1/recipes/{rid}/favourite", headers=h).json()["favourite"]
    assert admin_client.get(f"/api/v1/recipes/{rid}").json()["favourite"] is True

    custom = admin_client.post("/api/v1/collections", json={"name": "Xmas"}, headers=h).json()
    response = admin_client.put(f"/api/v1/recipes/{rid}/collections/{custom['id']}", headers=h)
    assert response.json()["contains"] is True
    asked = admin_client.get(f"/api/v1/collections?recipe_id={rid}").json()
    assert {c["name"]: c["contains"] for c in asked} == {
        "Liked": True,
        "Favourites": True,
        "Xmas": True,
    }
    # Liked follows likes only.
    by_hand = admin_client.delete(f"/api/v1/recipes/{rid}/collections/{liked['id']}", headers=h)
    assert by_hand.status_code == 400
    verdict(admin_client, rid, "dislike")
    lists = {c["kind"]: c for c in admin_client.get("/api/v1/collections").json()}
    assert lists["liked"]["recipe_count"] == 0


def test_scoring_formulas() -> None:
    assert scoring.tag_score(0, 0) == 0
    assert scoring.tag_score(2, 2) == pytest.approx(scoring.tag_score(1))  # two dislikes = 1 like
    assert scoring.tag_score(0, 6) == pytest.approx(-0.5)
    # A disliked tag pulls the preference down; liked tags still count.
    assert scoring.preference(0.5, [0.0, -0.5]) < scoring.preference(0.5, [0.0])
    assert 0 <= scoring.preference(0.0, [-1.0, -1.0]) <= 1


def test_merging_tags_keeps_recipe_scores(
    app: FastAPI, admin_client: TestClient, settings: Settings
) -> None:
    rid = add_recipe(admin_client, settings, "gratin")
    verdict(admin_client, rid, "like")
    with app.state.sessionmaker() as db:
        potato = db.scalar(select(Tag.id).where(Tag.name == "potato"))
        mozzarella = db.scalar(select(Tag.id).where(Tag.name == "mozzarella"))
    response = admin_client.post(
        "/api/v1/admin/tags/merge",
        json={"target_id": potato, "source_ids": [mozzarella]},
        headers=csrf(admin_client),
    )
    assert response.status_code == 200, response.text
    assert scores(app, "admin")[("tag", "potato")] == (1, 0)
    item = admin_client.get(f"/api/v1/recipes/{rid}").json()
    assert "mozzarella" not in {t["name"] for t in item["tags"]}


# --- admin -------------------------------------------------------------------------------


@pytest.fixture
def importer_calls(app: FastAPI) -> list[tuple[str, str, Any]]:
    calls: list[tuple[str, str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content) if request.content else None
        calls.append((request.method, request.url.path, body))
        if request.method == "DELETE":
            return httpx.Response(200, json={"removed": 2})
        return httpx.Response(202, json={"id": 7, "status": "queued", **(body or {})})

    app.state.importer = ImporterClient("http://i", "t", transport=httpx.MockTransport(handler))
    return calls


def test_admin_list_hide_and_delete(
    app: FastAPI,
    admin_client: TestClient,
    settings: Settings,
    importer_calls: list,
    user_client: TestClient,
) -> None:
    rid = add_recipe(admin_client, settings, "gratin")
    h = csrf(admin_client)
    page = admin_client.get("/api/v1/admin/recipes?q=grat").json()
    assert page["total"] == 1
    assert page["items"][0]["creator_name"] == "Nagi"
    assert user_client.get("/api/v1/admin/recipes").status_code == 403

    hidden = admin_client.patch(
        f"/api/v1/admin/recipes/{rid}", json={"status": "hidden"}, headers=h
    )
    assert hidden.json()["status"] == "hidden"
    assert ids(feed(user_client)) == []
    assert user_client.get(f"/api/v1/recipes/{rid}").status_code == 404

    verdict(admin_client, rid, "like")
    assert admin_client.delete(f"/api/v1/admin/recipes/{rid}", headers=h).status_code == 204
    assert importer_calls[-1][:2] == ("DELETE", "/api/videos/examplerecipes/gratin")
    with app.state.sessionmaker() as db:
        assert db.get(Recipe, rid) is None
    assert ("creator", "Nagi") not in scores(app, "admin")


# --- requests: recipe sites import recipes -----------------------------------------------


def test_requests_send_recipe_media_for_recipe_sites(
    app: FastAPI,
    admin_client: TestClient,
    settings: Settings,
    importer_calls: list,
    new_client: Callable[[], TestClient],
) -> None:
    h = csrf(admin_client)
    admin_client.post(
        "/api/v1/admin/sources",
        json={"name": "Example Recipes", "platform": "example", "base_url": SITE, "kind": "recipe"},
        headers=h,
    )
    create_user(admin_client, "rita", role="requester")
    rita = new_client()
    assert login(rita, "rita", USER_PASSWORD).status_code == 200
    rh = csrf(rita)

    rita.post("/api/v1/requests/import", json={"url": f"{SITE}/gratin/"}, headers=rh)
    assert importer_calls[-1][2] == {
        "url": f"{SITE}/gratin/",
        "limit": None,
        "media": "recipe",
        "platform": "example",
        "origin": "import",
        "requested_by": "rita",
    }
    rita.post("/api/v1/requests/import", json={"url": "https://www.youtube.com/x"}, headers=rh)
    assert "media" not in importer_calls[-1][2]

    rita.post(
        "/api/v1/requests/watches",
        json={"kind": "url", "url": f"{SITE}/sitemap_index.xml"},
        headers=rh,
    )
    assert importer_calls[-1][2]["media"] == "recipe"
    assert importer_calls[-1][2]["platform"] == "example"

    # (A super admin: the fake importer has no watch 3 for rita to own.)
    admin_client.patch(
        "/api/v1/requests/watches/3", json={"url": "https://www.youtube.com/@a"}, headers=h
    )
    assert importer_calls[-1][2]["media"] == "video"
