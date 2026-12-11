"""Tag merge rules: merging (or renaming) a tag keeps the old name, and later imports of
videos and recipes with that name get the kept tag."""

from __future__ import annotations

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.config import Settings
from app.models import Recipe, Tag, TagAlias, Video
from tests.conftest import csrf
from tests.test_feed import add_video
from tests.test_recipes import add_recipe
from tests.test_search_feed import tag_id

ADMIN = "/api/v1/admin"


def video_tags(app: FastAPI, video_id: int) -> list[str]:
    with app.state.sessionmaker() as db:
        return sorted(t.name for t in db.get(Video, video_id).tags)


def recipe_tags(app: FastAPI, recipe_id: int) -> list[str]:
    with app.state.sessionmaker() as db:
        return sorted(t.name for t in db.get(Recipe, recipe_id).tags)


def tag_names(app: FastAPI) -> set[str]:
    with app.state.sessionmaker() as db:
        return set(db.scalars(select(Tag.name)))


def merge(client: TestClient, target: int, *sources: int) -> dict:
    response = client.post(
        f"{ADMIN}/tags/merge",
        json={"target_id": target, "source_ids": list(sources)},
        headers=csrf(client),
    )
    assert response.status_code == 200, response.text
    return response.json()


def test_merged_names_go_to_the_kept_tag_on_import(
    app: FastAPI, admin_client: TestClient, settings: Settings
) -> None:
    add_video(admin_client, settings, "v1", 100, tags=["pasta"])
    add_video(admin_client, settings, "v2", 100, tags=["pastas", "dinner"])
    add_video(admin_client, settings, "v3", 100, tags=["pastarecipe"])
    pasta = tag_id(app, "pasta")
    merged = merge(admin_client, pasta, tag_id(app, "pastas"))
    assert merged["aliases"] == ["pastas"]

    # A new video with the merged name (or both names) gets the kept tag, once.
    v4 = add_video(admin_client, settings, "v4", 100, tags=["pastas", "pasta", "quick"])
    assert video_tags(app, v4) == ["pasta", "quick"]
    assert "pastas" not in tag_names(app)

    # Merging a tag that has rules of its own passes them on.
    other = tag_id(app, "pastarecipe")
    merge(admin_client, other, tag_id(app, "quick"))
    merged = merge(admin_client, pasta, other)
    assert merged["aliases"] == ["pastarecipe", "pastas", "quick"]
    v5 = add_video(admin_client, settings, "v5", 100, tags=["quick", "pastarecipe"])
    assert video_tags(app, v5) == ["pasta"]

    # Re-importing a video applies the rules too.
    add_video(admin_client, settings, "v2", 100, tags=["pastas", "dinner"])
    assert "pastas" not in tag_names(app)

    # Admin re-tagging with an old name gets the kept tag.
    v1 = add_video(admin_client, settings, "v1", 100, tags=["pasta"])
    response = admin_client.patch(
        f"{ADMIN}/videos/{v1}", json={"tags": ["Pastas", "Quick"]}, headers=csrf(admin_client)
    )
    assert response.status_code == 200, response.text
    assert video_tags(app, v1) == ["pasta"]


def test_recipes_follow_the_rules(
    app: FastAPI, admin_client: TestClient, settings: Settings
) -> None:
    first = add_recipe(admin_client, settings, "first")  # potato, mozzarella, side dish...
    add_recipe(admin_client, settings, "second", ingredient_tags=["potatoes"], categories=[])
    merge(admin_client, tag_id(app, "potato"), tag_id(app, "potatoes"))
    third = add_recipe(
        admin_client,
        settings,
        "third",
        ingredient_tags=["potatoes", "cheese"],
        categories=["potato"],
        courses=[],
        cuisines=[],
    )
    assert recipe_tags(app, third) == ["cheese", "potato"]
    assert "potatoes" not in tag_names(app)
    assert "potato" in recipe_tags(app, first)


def test_rename_keeps_the_old_name(
    app: FastAPI, admin_client: TestClient, settings: Settings
) -> None:
    h = csrf(admin_client)
    add_video(admin_client, settings, "v1", 100, tags=["curry"])
    curry = tag_id(app, "curry")
    renamed = admin_client.patch(f"{ADMIN}/tags/{curry}", json={"name": "Thai curry"}, headers=h)
    assert renamed.json()["aliases"] == ["curry"]
    v2 = add_video(admin_client, settings, "v2", 100, tags=["curry"])
    assert video_tags(app, v2) == ["thai curry"]

    # Renaming back drops the rule for the name it takes again.
    back = admin_client.patch(f"{ADMIN}/tags/{curry}", json={"name": "curry"}, headers=h)
    assert back.json()["aliases"] == ["thai curry"]

    # Another tag can't take a name that's merged into a different tag.
    add_video(admin_client, settings, "v3", 100, tags=["laksa"])
    clash = admin_client.patch(
        f"{ADMIN}/tags/{tag_id(app, 'laksa')}", json={"name": "thai curry"}, headers=h
    )
    assert clash.status_code == 409
    assert "merge rule" in clash.json()["detail"]


def test_remove_a_rule_and_delete_a_tag(
    app: FastAPI, admin_client: TestClient, settings: Settings
) -> None:
    h = csrf(admin_client)
    add_video(admin_client, settings, "v1", 100, tags=["pasta"])
    add_video(admin_client, settings, "v2", 100, tags=["pastas"])
    add_video(admin_client, settings, "v3", 100, tags=["noodles"])
    pasta = tag_id(app, "pasta")
    merge(admin_client, pasta, tag_id(app, "pastas"), tag_id(app, "noodles"))

    response = admin_client.delete(f"{ADMIN}/tags/{pasta}/aliases/pastas", headers=h)
    assert response.status_code == 200, response.text
    assert response.json()["aliases"] == ["noodles"]
    assert admin_client.delete(f"{ADMIN}/tags/{pasta}/aliases/pastas", headers=h).status_code == 404
    v4 = add_video(admin_client, settings, "v4", 100, tags=["pastas"])
    assert video_tags(app, v4) == ["pastas"]

    # Deleting the tag drops its rules: the name makes a new tag again.
    assert admin_client.delete(f"{ADMIN}/tags/{pasta}", headers=h).status_code == 204
    with app.state.sessionmaker() as db:
        assert db.scalars(select(TagAlias)).all() == []
    v5 = add_video(admin_client, settings, "v5", 100, tags=["noodles"])
    assert video_tags(app, v5) == ["noodles"]


def test_tag_list_shows_rules(app: FastAPI, admin_client: TestClient, settings: Settings) -> None:
    add_video(admin_client, settings, "v1", 100, tags=["pasta"])
    add_video(admin_client, settings, "v2", 100, tags=["pastas"])
    merge(admin_client, tag_id(app, "pasta"), tag_id(app, "pastas"))
    items = admin_client.get(f"{ADMIN}/tags", params={"q": "pasta"}).json()["items"]
    assert [(t["name"], t["aliases"]) for t in items] == [("pasta", ["pastas"])]
