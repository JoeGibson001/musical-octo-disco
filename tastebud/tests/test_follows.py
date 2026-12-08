"""Following creators: an instant fetch and a watch at the importer, the built-in
Following mood, and a lift in the main feed."""

from __future__ import annotations

import json
from collections.abc import Callable
from datetime import timedelta
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.config import Settings
from app.db import utcnow
from app.models import MOOD_FOLLOWING, Creator, Follow, Mood, User, Video
from app.services import ranking
from app.services.importer_client import ImporterClient
from tests.conftest import USER_PASSWORD, create_user, csrf, login
from tests.test_feed import add_video, ids, source_id

URL = "https://www.youtube.com/@andy_cooks/shorts"


class FakeImporter:
    def __init__(self) -> None:
        self.watches: dict[int, dict[str, Any]] = {}
        self.imports: list[dict[str, Any]] = []
        self.deleted: list[int] = []
        self.next_id = 1

    def handler(self, request: httpx.Request) -> httpx.Response:
        path, method = request.url.path, request.method
        body = json.loads(request.content) if request.content else {}
        if path == "/api/watches" and method == "GET":
            return httpx.Response(200, json=list(self.watches.values()))
        if path == "/api/watches" and method == "POST":
            watch = {"id": self.next_id, "enabled": True, "origin": "watch", **body}
            self.watches[watch["id"]] = watch
            self.next_id += 1
            return httpx.Response(201, json=watch)
        if path.startswith("/api/watches/") and method == "PATCH":
            watch = self.watches[int(path.rsplit("/", 1)[1])]
            watch.update(body)
            return httpx.Response(200, json=watch)
        if path.startswith("/api/watches/") and method == "DELETE":
            watch_id = int(path.rsplit("/", 1)[1])
            self.watches.pop(watch_id)
            self.deleted.append(watch_id)
            return httpx.Response(204)
        if path == "/api/import":
            self.imports.append(body)
            return httpx.Response(202, json={"id": 50 + len(self.imports), "status": "queued"})
        return httpx.Response(404, json={"detail": "nope"})


@pytest.fixture
def importer(app: FastAPI) -> FakeImporter:
    fake = FakeImporter()
    app.state.importer = ImporterClient(
        "http://i", "t", transport=httpx.MockTransport(fake.handler)
    )
    return fake


def _login(admin_client: TestClient, new_client: Callable[[], TestClient], name: str, role: str):
    create_user(admin_client, name, role=role)
    client = new_client()
    assert login(client, name, USER_PASSWORD).status_code == 200
    return client


@pytest.fixture
def rita(admin_client: TestClient, new_client: Callable[[], TestClient]) -> TestClient:
    return _login(admin_client, new_client, "rita", "requester")


def _creator(app: FastAPI, handle: str = "andy_cooks") -> int:
    with app.state.sessionmaker() as db:
        return db.scalar(select(Creator.id).where(Creator.handle == handle))


def _follow(client: TestClient, creator: int) -> httpx.Response:
    return client.put(f"/api/v1/requests/follows/{creator}", headers=csrf(client))


def _unfollow(client: TestClient, creator: int) -> httpx.Response:
    return client.delete(f"/api/v1/requests/follows/{creator}", headers=csrf(client))


def _following_mood(client: TestClient) -> dict[str, Any]:
    return next(m for m in client.get("/api/v1/moods").json() if m["kind"] == "following")


def test_follow_fetches_watches_and_fills_the_mood(
    app: FastAPI,
    admin_client: TestClient,
    rita: TestClient,
    new_client: Callable[[], TestClient],
    settings: Settings,
    importer: FakeImporter,
) -> None:
    add_video(admin_client, settings, "v1", 100)
    andy = _creator(app)
    mood = _following_mood(rita)
    assert (mood["name"], mood["rules"]) == ("Following", [])

    response = _follow(rita, andy)
    assert response.status_code == 200, response.text
    result = response.json()
    assert (result["following"], result["watch_id"], result["job_id"]) == (True, 1, 51)
    assert importer.watches[1]["url"] == URL
    assert importer.watches[1]["origin"] == "follow"
    assert importer.watches[1]["label"] == "@andy_cooks on YouTube"
    assert importer.imports == [
        {"url": URL, "limit": 30, "origin": "follow", "requested_by": "rita"}
    ]
    rules = _following_mood(rita)["rules"]
    assert [(r["entity_type"], r["entity_id"]) for r in rules] == [("creator", andy)]
    listed = rita.get("/api/v1/requests/follows").json()
    assert [c["id"] for c in listed] == [andy]

    # Following again is harmless, and a second follower reuses the watch.
    assert _follow(rita, andy).json()["watch_id"] == 1
    admin_client.put(f"/api/v1/requests/follows/{andy}", headers=csrf(admin_client))
    assert list(importer.watches) == [1]

    # Admin Creators shows how many follow them.
    rows = admin_client.get("/api/v1/admin/creators", params={"sort": "follows"}).json()
    assert (rows["items"][0]["id"], rows["items"][0]["follows"]) == (andy, 2)

    # The watch goes only when the last follower leaves.
    assert _unfollow(rita, andy).json()["watch_removed"] is False
    assert _following_mood(rita)["rules"] == []
    last = admin_client.delete(f"/api/v1/requests/follows/{andy}", headers=csrf(admin_client))
    assert last.json()["watch_removed"] is True
    assert importer.deleted == [1]
    assert _unfollow(rita, andy).json() == {
        "creator_id": andy,
        "following": False,
        "watch_id": None,
        "job_id": None,
        "watch_removed": False,
        "note": None,
    }


def test_a_hand_made_watch_stays_and_is_turned_on(
    app: FastAPI,
    admin_client: TestClient,
    rita: TestClient,
    settings: Settings,
    importer: FakeImporter,
) -> None:
    add_video(admin_client, settings, "v1", 100)
    andy = _creator(app)
    importer.watches[7] = {"id": 7, "url": URL, "enabled": False, "origin": "watch"}
    assert _follow(rita, andy).json()["watch_id"] == 7
    assert importer.watches[7]["enabled"] is True
    assert _unfollow(rita, andy).json()["watch_removed"] is False
    assert 7 in importer.watches


def test_who_can_follow(
    app: FastAPI,
    admin_client: TestClient,
    rita: TestClient,
    new_client: Callable[[], TestClient],
    settings: Settings,
    importer: FakeImporter,
) -> None:
    add_video(admin_client, settings, "v1", 100)
    andy = _creator(app)
    user = _login(admin_client, new_client, "uma", "user")
    assert _follow(user, andy).status_code == 403
    assert new_client().put(f"/api/v1/requests/follows/{andy}").status_code == 401
    assert _follow(rita, 999_999).status_code == 404
    # Standard users don't see the (empty) Following mood; requesters do.
    assert all(m["kind"] != "following" for m in user.get("/api/v1/moods").json())
    assert _following_mood(rita)["name"] == "Following"
    # A creator on a source rita can't see is not found.
    youtube = source_id(app, "youtube")
    with app.state.sessionmaker() as db:
        rita_id = db.scalar(select(User.id).where(User.username == "rita"))
    admin_client.put(
        f"/api/v1/admin/visibility/users/{rita_id}",
        json={"mode": "all_except", "source_ids": [youtube]},
        headers=csrf(admin_client),
    )
    assert _follow(rita, andy).status_code == 404


def test_the_following_mood_is_built_in(
    app: FastAPI, admin_client: TestClient, rita: TestClient, settings: Settings, importer
) -> None:
    add_video(admin_client, settings, "v1", 100)
    mood = _following_mood(rita)
    h = csrf(rita)
    path = f"/api/v1/moods/{mood['id']}"
    assert rita.patch(path, json={"name": "Mine"}, headers=h).status_code == 400
    rules = {"rules": [{"entity_type": "creator", "entity_id": _creator(app)}]}
    assert rita.patch(f"/api/v1/moods/{mood['id']}", json=rules, headers=h).status_code == 400
    assert rita.delete(f"/api/v1/moods/{mood['id']}", headers=h).status_code == 400
    sort = rita.patch(f"/api/v1/moods/{mood['id']}", json={"feed_sort": "newest"}, headers=h)
    assert sort.status_code == 200, sort.text
    # It's first in the list.
    assert rita.get("/api/v1/moods").json()[0]["id"] == mood["id"]


def test_following_lifts_the_feed(
    app: FastAPI, admin_client: TestClient, rita: TestClient, settings: Settings, importer
) -> None:
    popular = add_video(admin_client, settings, "p1", 1_000_000, creator="big_cooks")
    quiet = add_video(admin_client, settings, "q1", 10, creator="small_cooks")
    for n in range(2, 6):
        add_video(admin_client, settings, f"p{n}", 900_000 - n, creator="big_cooks")
    assert ids(rita.get("/api/v1/feed"))[-1] == quiet
    assert _follow(rita, _creator(app, "small_cooks")).status_code == 200
    # Their brand-new video climbs from last past less popular ones; the most popular stays first.
    with app.state.sessionmaker() as db:
        db.get(Video, quiet).published_at = utcnow()
        db.commit()
    order = ids(rita.get("/api/v1/feed"))
    assert order[0] == popular
    assert order.index(quiet) <= 3

    # Once it's old it only keeps the small preference lift.
    with app.state.sessionmaker() as db:
        db.get(Video, quiet).published_at = utcnow() - timedelta(days=60)
        db.commit()
    assert ids(rita.get("/api/v1/feed"))[-1] == quiet


def test_followed_rank_fades_with_age() -> None:
    now = utcnow()
    fresh = ranking.followed_rank(0.2, 0.5, 0.2, now, now)
    week = ranking.followed_rank(0.2, 0.5, 0.2, now - timedelta(days=7), now)
    old = ranking.followed_rank(0.2, 0.5, 0.2, now - timedelta(days=30), now)
    plain = ranking.rank(0.2, 0.5, 0.2)
    assert fresh > week > old > plain
    assert old == pytest.approx(ranking.rank(0.2, 0.8, 0.2))


def test_new_users_and_merges(
    app: FastAPI, admin_client: TestClient, rita: TestClient, settings: Settings, importer
) -> None:
    add_video(admin_client, settings, "v1", 100)
    add_video(admin_client, settings, "v2", 100, creator="andy_cooks2")
    andy, andy2 = _creator(app), _creator(app, "andy_cooks2")
    assert _follow(rita, andy2).status_code == 200
    merged = admin_client.post(
        "/api/v1/admin/creators/merge",
        json={"target_id": andy, "source_ids": [andy2]},
        headers=csrf(admin_client),
    )
    assert merged.status_code == 200, merged.text
    with app.state.sessionmaker() as db:
        assert [(f.creator_id) for f in db.scalars(select(Follow))] == [andy]
        kinds = db.scalars(select(Mood.kind).where(Mood.kind == MOOD_FOLLOWING)).all()
        users = db.scalars(select(User.id)).all()
        assert len(kinds) == len(users)  # everyone has one
    rules = _following_mood(rita)["rules"]
    assert [r["entity_id"] for r in rules] == [andy]


def test_existing_users_get_the_following_mood(tmp_path: Any) -> None:
    from alembic import command
    from alembic.config import Config
    from sqlalchemy import create_engine, text

    from app.db import MIGRATIONS_DIR

    url = f"sqlite:///{tmp_path / 'old.db'}"
    cfg = Config()
    cfg.set_main_option("script_location", str(MIGRATIONS_DIR))
    cfg.set_main_option("sqlalchemy.url", url)
    command.upgrade(cfg, "0018")
    engine = create_engine(url)
    with engine.begin() as conn:
        for name in ("joe", "sam"):
            conn.execute(
                text(
                    "INSERT INTO users (username, password_hash, role, is_active, created_at) "
                    "VALUES (:n, 'x', 'user', 1, '2026-12-01 00:00:00')"
                ),
                {"n": name},
            )
        conn.execute(
            text(
                "INSERT INTO moods (user_id, name, icon, sort_order, new_only, created_at) "
                "VALUES (2, 'following', '', 0, 0, '2026-12-01 00:00:00')"
            )
        )
    command.upgrade(cfg, "head")
    with engine.connect() as conn:
        rows = conn.execute(
            text("SELECT user_id, name, kind, sort_order FROM moods ORDER BY user_id, sort_order")
        ).all()
    assert [tuple(r) for r in rows] == [
        (1, "Following", "following", 0),
        (2, "Followed creators", "following", -1),
        (2, "following", "custom", 0),
    ]
    engine.dispose()
