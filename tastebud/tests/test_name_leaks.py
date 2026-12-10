"""Names of creators, tags and sources a viewer can't see never reach them: not in feed
titles, the Taste hide list or mood rules. And only super admins change where a
source's importer connects (base URL, proxy)."""

from __future__ import annotations

from collections.abc import Callable

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.config import Settings
from tests.conftest import csrf
from tests.test_admin_tiers import limited_admin, put
from tests.test_feed import add_video, source_id


def _setup(app: FastAPI, admin: TestClient, user: TestClient, settings: Settings) -> dict:
    add_video(admin, settings, "v1", 1000, tags=["pasta"])
    add_video(admin, settings, "o1", 5, platform="vimeo", tags=["secret"], creator="other")
    youtube, vimeo = source_id(app, "youtube"), source_id(app, "vimeo")
    alice = user.get("/api/v1/auth/me").json()["user"]["id"]
    put(admin, f"/visibility/users/{alice}", {"mode": "only", "source_ids": [youtube]})

    def first(path: str) -> int:
        return admin.get(f"/api/v1/admin/{path}").json()["items"][0]["id"]

    return {
        "alice": alice,
        "youtube": youtube,
        "vimeo": vimeo,
        "andy": first("creators?q=andy"),
        "other": first("creators?q=other"),
        "pasta": first("tags?q=pasta"),
        "secret": first("tags?q=secret"),
    }


def test_feed_titles_only_name_what_you_can_see(
    app: FastAPI, admin_client: TestClient, user_client: TestClient, settings: Settings
) -> None:
    ids = _setup(app, admin_client, user_client, settings)

    def title(flt: str) -> str | None:
        response = user_client.get(f"/api/v1/feed?filter={flt}")
        assert response.status_code == 200, response.text
        return response.json()["title"]

    assert title(f"creator:{ids['andy']}") == "Andy_Cooks"
    assert title(f"tag:{ids['pasta']}") == "#pasta"
    assert title(f"creator:{ids['other']}") is None
    assert title(f"tag:{ids['secret']}") is None
    assert title(f"source:{ids['vimeo']}") is None
    recipes = user_client.get(f"/api/v1/recipes/feed?filter=creator:{ids['other']}")
    assert recipes.json()["title"] is None


def test_taste_hides_only_what_you_can_see(
    app: FastAPI, admin_client: TestClient, user_client: TestClient, settings: Settings
) -> None:
    ids = _setup(app, admin_client, user_client, settings)
    h = csrf(user_client)
    assert user_client.put(f"/api/v1/hidden/creator/{ids['other']}", headers=h).status_code == 404
    assert user_client.put(f"/api/v1/hidden/tag/{ids['secret']}", headers=h).status_code == 404
    assert user_client.put(f"/api/v1/hidden/creator/{ids['andy']}", headers=h).status_code == 204
    names = [row["name"] for row in user_client.get("/api/v1/hidden").json()]
    assert names == ["Andy_Cooks"]
    # Once they can't see YouTube any more, it stays hidden but isn't named.
    put(admin_client, f"/visibility/users/{ids['alice']}", {"mode": "only", "source_ids": []})
    assert user_client.get("/api/v1/hidden").json() == []


def test_mood_rules_only_name_what_you_can_see(
    app: FastAPI, admin_client: TestClient, user_client: TestClient, settings: Settings
) -> None:
    ids = _setup(app, admin_client, user_client, settings)
    h = csrf(user_client)
    secret = {"entity_type": "tag", "entity_id": ids["secret"]}
    refused = user_client.post("/api/v1/moods", json={"name": "Nope", "rules": [secret]}, headers=h)
    assert refused.status_code == 400
    pasta = {"entity_type": "tag", "entity_id": ids["pasta"]}
    made = user_client.post("/api/v1/moods", json={"name": "Pasta", "rules": [pasta]}, headers=h)
    assert made.status_code == 201, made.text
    mood = made.json()
    assert [r["name"] for r in mood["rules"]] == ["pasta"]

    put(admin_client, f"/visibility/users/{ids['alice']}", {"mode": "only", "source_ids": []})
    shown = next(m for m in user_client.get("/api/v1/moods").json() if m["id"] == mood["id"])
    assert shown["rules"] == []
    # Saving the mood with the rules they can see keeps the one they can't.
    patched = user_client.patch(f"/api/v1/moods/{mood['id']}", json={"rules": []}, headers=h)
    assert patched.status_code == 200, patched.text
    put(admin_client, f"/visibility/users/{ids['alice']}", {"mode": "all"})
    shown = next(m for m in user_client.get("/api/v1/moods").json() if m["id"] == mood["id"])
    assert [r["name"] for r in shown["rules"]] == ["pasta"]


def test_only_super_admins_change_base_url_or_proxy(
    app: FastAPI,
    admin_client: TestClient,
    new_client: Callable[[], TestClient],
    settings: Settings,
) -> None:
    youtube = source_id(app, "youtube")
    vic = limited_admin(
        admin_client, new_client, "vic", mode="only", source_ids=[youtube], videos=True
    )
    path = f"/api/v1/admin/sources/{youtube}"
    h = csrf(vic)
    assert vic.patch(path, json={"use_proxy": False}, headers=h).status_code == 403
    moved = vic.patch(path, json={"base_url": "https://evil.example"}, headers=h)
    assert moved.status_code == 403
    # Sending the values unchanged (the edit form does) and other fields is fine.
    same = vic.patch(
        path,
        json={"base_url": "https://www.youtube.com/", "use_proxy": True, "name": "YT"},
        headers=h,
    )
    assert same.status_code == 200, same.text
    assert same.json()["name"] == "YT"
    by_super = admin_client.patch(path, json={"use_proxy": False}, headers=csrf(admin_client))
    assert by_super.status_code == 200


def test_search_finds_only_what_you_can_see(
    app: FastAPI,
    admin_client: TestClient,
    user_client: TestClient,
    new_client: Callable[[], TestClient],
    settings: Settings,
) -> None:
    ids = _setup(app, admin_client, user_client, settings)
    creators = user_client.get("/api/v1/creators?q=o").json()
    assert [c["name"] for c in creators] == ["Andy_Cooks"]  # not "Other"
    assert user_client.get("/api/v1/tags?q=secret").json() == []
    # Guests can search too, within what guests may see (nothing yet).
    guest = new_client()
    assert guest.get("/api/v1/creators").json() == []
    put(admin_client, "/visibility/guest", {"mode": "only", "source_ids": [ids["vimeo"]]})
    assert [t["name"] for t in guest.get("/api/v1/tags").json()] == ["secret"]


def test_taste_scores_only_name_what_you_can_see(
    app: FastAPI, admin_client: TestClient, user_client: TestClient, settings: Settings
) -> None:
    ids = _setup(app, admin_client, user_client, settings)
    video = user_client.get("/api/v1/feed").json()["items"][0]["id"]
    liked = user_client.put(
        f"/api/v1/videos/{video}/verdict", json={"value": "like"}, headers=csrf(user_client)
    )
    assert liked.status_code == 200
    assert [s["name"] for s in user_client.get("/api/v1/scores?type=tag").json()] == ["pasta"]
    put(admin_client, f"/visibility/users/{ids['alice']}", {"mode": "only", "source_ids": []})
    assert user_client.get("/api/v1/scores?type=tag").json() == []
    assert user_client.get("/api/v1/scores?type=creator").json() == []


def test_requesters_fetch_only_tags_and_creators_they_can_see(
    app: FastAPI,
    admin_client: TestClient,
    user_client: TestClient,
    new_client: Callable[[], TestClient],
    settings: Settings,
) -> None:
    from tests.conftest import USER_PASSWORD, create_user, login

    ids = _setup(app, admin_client, user_client, settings)
    made = create_user(admin_client, "rita", role="requester")
    only_youtube = {"mode": "only", "source_ids": [ids["youtube"]]}
    put(admin_client, f"/visibility/users/{made['id']}", only_youtube)
    rita = new_client()
    assert login(rita, "rita", USER_PASSWORD).status_code == 200
    secret = {"kind": "tag", "id": ids["secret"], "source_id": ids["youtube"]}
    response = rita.post("/api/v1/requests/fetch", json=secret, headers=csrf(rita))
    assert response.status_code == 404
    assert "secret" not in response.text


def test_hidden_creators_pictures_only_for_admins(
    app: FastAPI, admin_client: TestClient, user_client: TestClient, settings: Settings
) -> None:
    from app.models import Creator

    ids = _setup(app, admin_client, user_client, settings)
    assert user_client.get(f"/media/avatars/{ids['andy']}").status_code == 200
    with app.state.sessionmaker() as db:
        db.get(Creator, ids["andy"]).is_hidden = True
        db.commit()
    assert user_client.get(f"/media/avatars/{ids['andy']}").status_code == 404
    assert admin_client.get(f"/media/avatars/{ids['andy']}").status_code == 200
