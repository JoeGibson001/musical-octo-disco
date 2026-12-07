"""Two tiers of admin: super admins see everything; admins only the sources they can see
themselves, and no video tools when videos are off for them."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.config import Settings
from app.services.importer_client import ImporterClient
from tests.conftest import USER_PASSWORD, create_user, csrf, login
from tests.test_feed import add_video, source_id
from tests.test_recipes import add_recipe, recipe_source_id


def put(client: TestClient, path: str, body: dict[str, Any]) -> httpx.Response:
    return client.put(f"/api/v1/admin{path}", json=body, headers=csrf(client))


def limited_admin(
    admin_client: TestClient,
    new_client: Callable[[], TestClient],
    name: str,
    *,
    mode: str,
    source_ids: list[int],
    videos: bool,
) -> TestClient:
    made = create_user(admin_client, name, role="admin")
    saved = put(
        admin_client,
        f"/visibility/users/{made['id']}",
        {"mode": mode, "source_ids": source_ids, "videos": videos},
    )
    assert saved.status_code == 200, saved.text
    c = new_client()
    assert login(c, name, USER_PASSWORD).status_code == 200
    return c


@pytest.fixture
def library(admin_client: TestClient, settings: Settings) -> dict[str, int]:
    video = add_video(admin_client, settings, "v1", 1000, tags=["pasta"])
    recipe = add_recipe(admin_client, settings, "pie")
    return {"video": video, "recipe": recipe}


@pytest.fixture
def fake_importer(app: FastAPI) -> list[tuple[str, str]]:
    calls: list[tuple[str, str]] = []
    watches = [
        {"id": 1, "label": "@andy_cooks on YouTube", "source_id": None,
         "url": "https://www.youtube.com/@andy_cooks/shorts"},
        {"id": 2, "label": "Recipes", "source_id": None,
         "url": "https://www.example-recipes.com/sitemap_index.xml"},
    ]  # fmt: skip
    jobs = [{"id": 10, "url": w["url"]} for w in watches]

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append((request.method, request.url.path))
        path = request.url.path
        if path == "/api/watches" and request.method == "GET":
            return httpx.Response(200, json=watches)
        if path == "/api/jobs":
            return httpx.Response(200, json=jobs)
        if path == "/api/schedule":
            slots = [{"watch_id": w["id"], "label": w["label"]} for w in watches]
            cooldowns = [{"source_key": "youtube"}, {"source_key": "examplerecipes"}]
            return httpx.Response(200, json={"day": "x", "slots": slots, "cooldowns": cooldowns})
        return httpx.Response(200, json={"id": 1})

    app.state.importer = ImporterClient(
        "http://importer", "t", transport=httpx.MockTransport(handler)
    )
    return calls


def test_first_admin_is_a_super_admin(admin_client: TestClient) -> None:
    me = admin_client.get("/api/v1/auth/me").json()["user"]
    assert me["role"] == "superadmin"


def test_recipe_only_admin_sees_no_video_admin(
    app: FastAPI,
    admin_client: TestClient,
    new_client: Callable[[], TestClient],
    library: dict[str, int],
) -> None:
    recipes_id = recipe_source_id(app)
    youtube = source_id(app, "youtube")
    rose = limited_admin(
        admin_client, new_client, "rose", mode="only", source_ids=[recipes_id], videos=False
    )
    assert rose.get("/admin").status_code == 200  # the page itself
    for path in ("/videos", "/tags", "/creators", "/tags/similar", f"/videos/{library['video']}"):
        assert rose.get(f"/api/v1/admin{path}").status_code == 403, path
    assert [s["id"] for s in rose.get("/api/v1/admin/sources").json()] == [recipes_id]
    assert [r["id"] for r in rose.get("/api/v1/admin/recipes").json()["items"]] == [
        library["recipe"]
    ]
    patch = rose.patch(
        f"/api/v1/admin/sources/{youtube}", json={"name": "Mine"}, headers=csrf(rose)
    )
    assert patch.status_code == 404
    new = {"name": "X", "platform": "x", "base_url": "https://x.test"}
    assert rose.post("/api/v1/admin/sources", json=new, headers=csrf(rose)).status_code == 403
    for path in ("/plugins", "/importer/status"):
        assert rose.get(f"/api/v1/admin{path}").status_code == 403, path
    # The super admin still sees everything.
    assert admin_client.get("/api/v1/admin/videos").json()["total"] == 1


def test_video_admin_sees_only_their_sources(
    app: FastAPI,
    admin_client: TestClient,
    settings: Settings,
    new_client: Callable[[], TestClient],
    library: dict[str, int],
) -> None:
    youtube = source_id(app, "youtube")
    add_video(admin_client, settings, "o1", 5, platform="vimeo", tags=["secret"], creator="other")
    vic = limited_admin(
        admin_client, new_client, "vic", mode="only", source_ids=[youtube], videos=True
    )
    videos = vic.get("/api/v1/admin/videos").json()
    assert [v["id"] for v in videos["items"]] == [library["video"]]
    tags = {t["name"] for t in vic.get("/api/v1/admin/tags").json()["items"]}
    assert "pasta" in tags and "secret" not in tags
    creators = {c["name"] for c in vic.get("/api/v1/admin/creators").json()["items"]}
    assert creators == {"Andy_Cooks"}
    assert vic.get("/api/v1/admin/recipes").json()["items"] == []
    other = admin_client.get("/api/v1/admin/videos?q=o1").json()["items"][0]["id"]
    assert vic.get(f"/api/v1/admin/videos/{other}").status_code == 404
    hide = vic.patch(f"/api/v1/admin/videos/{other}", json={"status": "hidden"}, headers=csrf(vic))
    assert hide.status_code == 404
    # Hidden videos on their own source still open for them (the media library needs it).
    mine = vic.patch(
        f"/api/v1/admin/videos/{library['video']}", json={"status": "hidden"}, headers=csrf(vic)
    )
    assert mine.status_code == 200
    assert vic.get(f"/media/thumbs/{library['video']}").status_code == 200
    assert vic.get(f"/media/thumbs/{other}").status_code == 404


def test_limited_admins_manage_only_accounts_within_reach(
    app: FastAPI,
    admin_client: TestClient,
    user_client: TestClient,
    new_client: Callable[[], TestClient],
    library: dict[str, int],
) -> None:
    recipes_id = recipe_source_id(app)
    youtube = source_id(app, "youtube")
    rose = limited_admin(
        admin_client, new_client, "rose", mode="only", source_ids=[recipes_id], videos=False
    )
    listed = {u["username"]: u["can_manage"] for u in rose.get("/api/v1/admin/users").json()}
    # alice sees everything (mode all), admin is a super admin, rose is rose.
    assert listed == {"admin": False, "alice": False, "rose": False}
    alice_id = next(
        u["id"] for u in admin_client.get("/api/v1/admin/users").json() if u["username"] == "alice"
    )
    patch = rose.patch(
        f"/api/v1/admin/users/{alice_id}", json={"is_active": False}, headers=csrf(rose)
    )
    assert patch.status_code == 403
    rows = {r["subject"]: r for r in rose.get("/api/v1/admin/visibility").json()}
    alice_row = rows[f"user:{alice_id}"]
    assert (alice_row["can_edit"], alice_row["source_ids"]) == (False, [])
    assert put(rose, f"/visibility/users/{alice_id}", {"mode": "only"}).status_code == 403

    # No super admins from a limited admin.
    bad = rose.post(
        "/api/v1/admin/users",
        json={"username": "sue", "password": USER_PASSWORD, "role": "superadmin"},
        headers=csrf(rose),
    )
    assert bad.status_code == 403

    # A new account she makes sees no more than she does, so she can manage it.
    bob = rose.post(
        "/api/v1/admin/users",
        json={"username": "bob", "password": USER_PASSWORD, "role": "user"},
        headers=csrf(rose),
    ).json()
    assert bob["can_manage"] is True
    row = next(
        r for r in admin_client.get("/api/v1/admin/visibility").json() if r["username"] == "bob"
    )
    assert (row["mode"], row["source_ids"], row["videos"]) == ("only", [recipes_id], False)

    # "All" from her keeps the sources she can't see hidden from bob.
    saved = put(rose, f"/visibility/users/{bob['id']}", {"mode": "all", "videos": True})
    assert saved.status_code == 200, saved.text
    row = next(
        r for r in admin_client.get("/api/v1/admin/visibility").json() if r["username"] == "bob"
    )
    assert row["mode"] == "all_except" and youtube in row["source_ids"]
    assert row["videos"] is False  # she has no videos, so she can't turn them on
    # Sources she can't see can't be listed.
    sneaky = put(rose, f"/visibility/users/{bob['id']}", {"mode": "only", "source_ids": [youtube]})
    assert sneaky.status_code == 400


def test_request_panel_lists_only_visible_sources(
    app: FastAPI,
    admin_client: TestClient,
    new_client: Callable[[], TestClient],
    fake_importer: list[tuple[str, str]],
    library: dict[str, int],
) -> None:
    recipes_id = recipe_source_id(app)
    rose = limited_admin(
        admin_client, new_client, "rose", mode="only", source_ids=[recipes_id], videos=False
    )
    assert [w["id"] for w in rose.get("/api/v1/requests/watches").json()] == [2]
    assert len(admin_client.get("/api/v1/requests/watches").json()) == 2
    assert [j["url"] for j in rose.get("/api/v1/requests/jobs").json()] == [
        "https://www.example-recipes.com/sitemap_index.xml"
    ]
    schedule = rose.get("/api/v1/admin/schedule").json()
    assert [s["watch_id"] for s in schedule["slots"]] == [2]
    assert [c["source_key"] for c in schedule["cooldowns"]] == ["examplerecipes"]
    h = csrf(rose)
    assert rose.post("/api/v1/requests/watches/1/check", headers=h).status_code == 404
    assert rose.post("/api/v1/requests/watches/2/check", headers=h).status_code == 202
    assert rose.delete("/api/v1/admin/cooldowns/youtube", headers=h).status_code == 404
    imported = rose.post(
        "/api/v1/requests/import", json={"url": "https://www.youtube.com/watch?v=x"}, headers=h
    )
    assert imported.status_code == 400


def test_existing_admins_become_super_admins(tmp_path: Any) -> None:
    from alembic import command
    from alembic.config import Config
    from sqlalchemy import create_engine, text

    from app.db import MIGRATIONS_DIR

    url = f"sqlite:///{tmp_path / 'old.db'}"
    cfg = Config()
    cfg.set_main_option("script_location", str(MIGRATIONS_DIR))
    cfg.set_main_option("sqlalchemy.url", url)
    command.upgrade(cfg, "0012")
    engine = create_engine(url)
    with engine.begin() as conn:
        for name, role in (("old", "admin"), ("rita", "requester")):
            conn.execute(
                text(
                    "INSERT INTO users (username, password_hash, role, is_active, created_at) "
                    "VALUES (:n, 'x', :r, 1, '2026-12-01 00:00:00')"
                ),
                {"n": name, "r": role},
            )
    command.upgrade(cfg, "head")
    with engine.connect() as conn:
        roles = dict(conn.execute(text("SELECT username, role FROM users")).all())
    assert roles == {"old": "superadmin", "rita": "requester"}
    engine.dispose()


def test_recipe_only_users_can_find_mood_rules(
    app: FastAPI, admin_client: TestClient, user_client: TestClient, library: dict[str, int]
) -> None:
    alice = user_client.get("/api/v1/auth/me").json()["user"]["id"]
    put(admin_client, f"/visibility/users/{alice}", {"mode": "all", "videos": False})
    tags = user_client.get("/api/v1/tags?limit=50").json()
    assert "pasta" not in {t["name"] for t in tags}  # only on the video
    potato = next(t for t in tags if t["name"] == "potato")
    assert (potato["video_count"], potato["recipe_count"]) == (0, 1)
    assert user_client.get("/api/v1/creators").json()  # the recipe's author
