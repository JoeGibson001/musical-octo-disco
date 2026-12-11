"""Picks: Movies and TV (Jellyfin, set in .env) and Date ideas. CLAUDE.md section 22."""

from __future__ import annotations

import json
from collections.abc import Callable
from datetime import timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.config import Settings
from app.db import utcnow
from app.models import DateArea, Pick
from app.services.importer_client import ImporterClient
from tests.conftest import INTERNAL_TOKEN, USER_PASSWORD, create_user, csrf, login, make_settings
from tests.test_links import link

INTERNAL = {"Authorization": f"Bearer {INTERNAL_TOKEN}"}
KEY = "jellyfin-secret-key"


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return make_settings(
        tmp_path,
        jellyfin_url="http://jellyfin.lan:8096",
        jellyfin_api_key=KEY,
        jellyfin_link_url="https://jf.example.com",
    )


@pytest.fixture
def importer(app: FastAPI) -> dict[str, Any]:
    state: dict[str, Any] = {"imports": [], "research": [], "watches": []}

    def handler(request: httpx.Request) -> httpx.Response:
        path, method = request.url.path, request.method
        if method == "POST" and path == "/api/import":
            state["imports"].append(json.loads(request.content))
            return httpx.Response(202, json={"id": 10 + len(state["imports"])})
        if method == "POST" and path == "/api/research":
            state["research"].append(json.loads(request.content))
            return httpx.Response(202, json={"id": 100 + len(state["research"])})
        if path == "/api/watches" and method == "GET":
            return httpx.Response(200, json=state["watches"])
        if path == "/api/watches" and method == "POST":
            watch = {"id": len(state["watches"]) + 1, **json.loads(request.content)}
            state["watches"].append(watch)
            return httpx.Response(201, json=watch)
        if path == "/api/status":
            return httpx.Response(200, json={"claude": {"ready": True}})
        return httpx.Response(404, json={"detail": "Not found"})

    app.state.importer = ImporterClient(
        "http://importer", "t", transport=httpx.MockTransport(handler)
    )
    return state


def register(client: TestClient, **fields: Any) -> int:
    body = {
        "platform": "jellyfin",
        "external_id": "m1",
        "kind": "watch",
        "title": "A film",
        "subtitle": "Movie, 2020",
        "description": "Good.",
        "url": "https://jf.example.com/web/#/details?id=m1&serverId=s",
        "info": {"type": "movie", "year": 2020},
        "tags": ["drama"],
        "rating": 7.0,
        **fields,
    }
    response = client.post("/internal/picks", json=body, headers=INTERNAL)
    assert response.status_code == 200, response.text
    return response.json()["id"]


def feed(client: TestClient, kind: str = "watch", flt: str | None = None) -> dict[str, Any]:
    query = f"?filter={flt}" if flt else ""
    response = client.get(f"/api/v1/picks/{kind}/feed{query}")
    assert response.status_code == 200, response.text
    return response.json()


def judge(client: TestClient, pick_id: int, value: str) -> dict[str, Any]:
    response = client.put(
        f"/api/v1/picks/item/{pick_id}/verdict", json={"value": value}, headers=csrf(client)
    )
    assert response.status_code == 200, response.text
    return response.json()


@pytest.fixture
def bob(admin_client: TestClient, new_client: Callable[[], TestClient]) -> TestClient:
    create_user(admin_client, "bob")
    c = new_client()
    assert login(c, "bob", USER_PASSWORD).status_code == 200
    return c


def test_jellyfin_source_comes_from_env(admin_client: TestClient) -> None:
    sources = admin_client.get("/api/v1/admin/sources").json()
    jf = next(s for s in sources if s["platform"] == "jellyfin")
    assert (jf["kind"], jf["base_url"], jf["link_url"]) == (
        "watch",
        "http://jellyfin.lan:8096",
        "https://jf.example.com",
    )
    assert KEY not in json.dumps(sources)
    creds = admin_client.get("/internal/sources/jellyfin/credentials", headers=INTERNAL).json()
    assert creds["api_key"] == KEY
    assert admin_client.get("/internal/sources/jellyfin/credentials").status_code == 401
    # Not a site the request panel imports links from.
    names = [s["platform"] for s in admin_client.get("/api/v1/requests/sources").json()]
    assert "jellyfin" not in names and "dateideas" not in names


def test_watch_feed_verdicts_and_matches(admin_client: TestClient, bob: TestClient) -> None:
    first = register(admin_client, external_id="m1", rating=8.0)
    second = register(admin_client, external_id="m2", title="Another", rating=6.0)
    assert [p["id"] for p in feed(bob)["items"]] == [first, second]
    assert feed(bob)["items"][0]["thumb_url"] is None

    assert judge(bob, first, "like")["matches"] == []
    assert [p["id"] for p in feed(bob)["items"]] == [second]
    assert [p["id"] for p in feed(bob, flt="liked")["items"]] == [first]

    link(admin_client, bob)
    bob_id = bob.get("/api/v1/auth/me").json()["user"]["id"]
    assert [p["id"] for p in feed(admin_client, flt=f"partner:{bob_id}")["items"]] == [first]
    matched = judge(admin_client, first, "like")
    assert [u["username"] for u in matched["matches"]] == ["bob"]
    assert [p["id"] for p in feed(admin_client, flt=f"match:{bob_id}")["items"]] == [first]
    counts = admin_client.get(f"/api/v1/picks/links/{bob_id}").json()
    assert {c["kind"]: c["both_like"] for c in counts} == {"watch": 1, "date": 0}

    # Undo, and a stranger's filter is a 404.
    response = bob.delete(f"/api/v1/picks/item/{first}/verdict", headers=csrf(bob))
    assert response.json()["verdict"] is None
    assert bob.get("/api/v1/picks/watch/feed?filter=match:9999").status_code == 404


def test_gone_from_the_server(admin_client: TestClient) -> None:
    register(admin_client, external_id="m1")
    register(admin_client, external_id="m2")
    response = admin_client.post(
        "/internal/picks/present",
        json={"platform": "jellyfin", "external_ids": ["m2"]},
        headers=INTERNAL,
    )
    assert response.json() == {"gone": 1, "back": 0}
    assert [p["title"] for p in feed(admin_client)["items"]] == ["A film"]
    assert len(feed(admin_client)["items"]) == 1


def test_guests_get_nothing(client: TestClient) -> None:
    assert client.get("/api/v1/picks/watch/feed").status_code == 401


def test_sync_now_makes_the_daily_watch(admin_client: TestClient, importer: dict) -> None:
    jf = next(
        s for s in admin_client.get("/api/v1/admin/sources").json() if s["platform"] == "jellyfin"
    )
    response = admin_client.post(
        f"/api/v1/admin/sources/{jf['id']}/sync", headers=csrf(admin_client)
    )
    assert response.status_code == 200, response.text
    assert importer["watches"][0]["media"] == "jellyfin"
    assert importer["imports"][0]["media"] == "jellyfin"
    admin_client.post(f"/api/v1/admin/sources/{jf['id']}/sync", headers=csrf(admin_client))
    assert len(importer["watches"]) == 1


# --- date ideas ---------------------------------------------------------------------------


def idea(client: TestClient, title: str, area: str, **fields: Any) -> int:
    return register(
        client,
        platform="dateideas",
        kind="date",
        external_id=title.lower().replace(" ", "-"),
        title=title,
        subtitle="Somewhere",
        url="",
        info={"appeal": fields.pop("appeal", 7), "price": "$"},
        tags=["food"],
        rating=None,
        area_key=area,
        **fields,
    )


def test_home_area_research_and_shared_pool(
    admin_client: TestClient, bob: TestClient, importer: dict, app: FastAPI
) -> None:
    assert feed(bob, "date")["home"] is None
    response = bob.put(
        "/api/v1/picks/dates/home", json={"place": "Newtown,  Sydney"}, headers=csrf(bob)
    )
    assert response.json()["home"] == "Newtown, Sydney"
    assert [r["place"] for r in importer["research"]] == ["Newtown, Sydney"]
    assert importer["research"][0]["area_key"] == "newtown, sydney"
    assert feed(bob, "date")["researching"] is True

    near = idea(admin_client, "Pasta night", "newtown, sydney", appeal=9)
    # The run's ideas have arrived, so it's no longer researching.
    assert feed(bob, "date")["researching"] is False
    idea(admin_client, "Elsewhere", "hobart")
    old = idea(
        admin_client,
        "Past festival",
        "newtown, sydney",
        starts_on="2020-01-01",
        ends_on="2020-01-02",
    )
    data = feed(bob, "date")
    assert [p["id"] for p in data["items"]] == [near]
    assert old not in [p["id"] for p in data["items"]]

    # A linked account sees ideas for both homes.
    admin_client.put(
        "/api/v1/picks/dates/home", json={"place": "Hobart"}, headers=csrf(admin_client)
    )
    link(admin_client, bob)
    titles = {p["title"] for p in feed(bob, "date")["items"]}
    assert titles == {"Pasta night", "Elsewhere"}
    assert feed(bob, "date")["partner_homes"] == ["Hobart"]


def test_running_out_asks_for_more_only_when_switched_on(
    admin_client: TestClient, bob: TestClient, importer: dict, app: FastAPI
) -> None:
    bob.put("/api/v1/picks/dates/home", json={"place": "Newtown"}, headers=csrf(bob))
    assert len(importer["research"]) == 1
    with app.state.sessionmaker() as db:
        area = db.query(DateArea).one()
        area.last_requested_at = utcnow() - timedelta(hours=7)
        db.commit()
    feed(bob, "date")  # off by default: one run per place
    assert len(importer["research"]) == 1
    admin_client.put(
        "/api/v1/admin/dates/settings", json={"more_when_out": True}, headers=csrf(admin_client)
    )
    feed(bob, "date")
    assert len(importer["research"]) == 2
    assert importer["research"][1]["requested_by"] == "bob"


def test_trips(admin_client: TestClient, bob: TestClient, importer: dict) -> None:
    response = bob.post(
        "/api/v1/picks/dates/trips",
        json={"place": "Hobart", "starts_on": "2099-01-03", "ends_on": "2099-01-06"},
        headers=csrf(bob),
    )
    assert response.status_code == 201, response.text
    (trip,) = response.json()["trips"]
    assert trip["mine"] and trip["place"] == "Hobart"
    assert importer["research"][-1]["starts_on"] == "2099-01-03"

    any_time = idea(admin_client, "MONA", "hobart")
    during = idea(admin_client, "Festival", "hobart", starts_on="2099-01-05", ends_on="2099-01-05")
    idea(admin_client, "Later", "hobart", starts_on="2099-03-01", ends_on="2099-03-01")
    got = {p["id"] for p in feed(bob, "date", f"trip:{trip['id']}")["items"]}
    assert got == {any_time, during}

    # A linked account sees the trip; others can't open it.
    assert admin_client.get(f"/api/v1/picks/date/feed?filter=trip:{trip['id']}").status_code == 404
    link(admin_client, bob)
    assert feed(admin_client, "date", f"trip:{trip['id']}")["title"] == "Hobart"

    bad = bob.post(
        "/api/v1/picks/dates/trips",
        json={"place": "Hobart", "starts_on": "2099-01-06", "ends_on": "2099-01-03"},
        headers=csrf(bob),
    )
    assert bad.status_code == 400
    assert (
        bob.delete(f"/api/v1/picks/dates/trips/{trip['id']}", headers=csrf(bob)).status_code == 204
    )


def test_admin_date_settings(admin_client: TestClient, bob: TestClient, importer: dict) -> None:
    assert bob.get("/api/v1/admin/dates").status_code == 403
    # A new area's first run is listed as that, not as running out.
    admin_client.put(
        "/api/v1/picks/dates/home", json={"place": "Hobart"}, headers=csrf(admin_client)
    )
    runs = admin_client.get("/api/v1/admin/dates").json()["runs"]
    assert [(r["place"], r["reason"]) for r in runs] == [("Hobart", "area")]
    importer["research"].clear()
    data = admin_client.get("/api/v1/admin/dates").json()
    assert data["settings"] == {
        "enabled": True,
        "ideas_per_run": 20,
        "monthly_cap": 5,
        "weekly_refresh": False,
        "more_when_out": False,
        "refresh_days": 7,
        "user_daily": 3,
    }
    assert data["claude_ready"] is True
    response = admin_client.put(
        "/api/v1/admin/dates/settings",
        json={"ideas_per_run": 12, "enabled": False},
        headers=csrf(admin_client),
    )
    assert response.json()["settings"]["ideas_per_run"] == 12
    bad = admin_client.put(
        "/api/v1/admin/dates/settings", json={"ideas_per_run": 99}, headers=csrf(admin_client)
    )
    assert bad.status_code == 400
    # Turned off: a new home isn't researched.
    bob.put("/api/v1/picks/dates/home", json={"place": "Newtown"}, headers=csrf(bob))
    assert importer["research"] == []


def test_plain_admin_manages_it_too(
    admin_client: TestClient, new_client: Callable[[], TestClient], importer: dict
) -> None:
    create_user(admin_client, "ann", role="admin")
    ann = new_client()
    assert login(ann, "ann", USER_PASSWORD).status_code == 200
    assert ann.get("/api/v1/admin/dates").status_code == 200
    response = ann.put("/api/v1/admin/dates/settings", json={"user_daily": 5}, headers=csrf(ann))
    assert response.status_code == 200, response.text


def test_poster_needs_a_visible_pick(
    admin_client: TestClient, bob: TestClient, app: FastAPI, settings: Settings
) -> None:
    pick_id = register(admin_client, thumb_path="thumbs/jellyfin/m1.jpg")
    path = settings.media_dir / "thumbs/jellyfin/m1.jpg"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"\xff\xd8jpeg")
    assert feed(bob)["items"][0]["thumb_url"] == f"/media/pick-thumbs/{pick_id}"
    assert bob.get(f"/media/pick-thumbs/{pick_id}").status_code == 200
    with app.state.sessionmaker() as db:
        db.get(Pick, pick_id).status = "gone"
        db.commit()
    assert bob.get(f"/media/pick-thumbs/{pick_id}").status_code == 404


def test_same_place_is_researched_once(
    admin_client: TestClient, bob: TestClient, importer: dict, app: FastAPI
) -> None:
    bob.put("/api/v1/picks/dates/home", json={"place": "Newtown"}, headers=csrf(bob))
    assert importer["research"][0]["monthly_cap"] == 5
    # Someone else picks the same place while it's being researched: no second run.
    admin_client.put(
        "/api/v1/picks/dates/home", json={"place": "newtown"}, headers=csrf(admin_client)
    )
    assert len(importer["research"]) == 1
    # ... nor once its ideas are in, however long ago.
    idea(admin_client, "Pasta night", "newtown")
    with app.state.sessionmaker() as db:
        db.query(DateArea).one().last_requested_at = utcnow() - timedelta(days=60)
        db.commit()
    admin_client.delete("/api/v1/picks/dates/home", headers=csrf(admin_client))
    admin_client.put(
        "/api/v1/picks/dates/home", json={"place": "Newtown"}, headers=csrf(admin_client)
    )
    assert len(importer["research"]) == 1


def test_no_weekly_refresh_unless_switched_on(
    admin_client: TestClient, bob: TestClient, importer: dict, app: FastAPI
) -> None:
    from app.services import date_ideas

    bob.put("/api/v1/picks/dates/home", json={"place": "Newtown"}, headers=csrf(bob))
    with app.state.sessionmaker() as db:
        db.query(DateArea).one().last_requested_at = utcnow() - timedelta(days=30)
        db.commit()
        assert date_ideas.weekly(db, app.state.importer) == 0
    admin_client.put(
        "/api/v1/admin/dates/settings", json={"weekly_refresh": True}, headers=csrf(admin_client)
    )
    with app.state.sessionmaker() as db:
        assert date_ideas.weekly(db, app.state.importer) == 1
