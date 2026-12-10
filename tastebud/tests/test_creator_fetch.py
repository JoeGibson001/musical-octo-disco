"""Opening a creator's videos asks the importer for more of them, at most every few
minutes and deeper each time, and the app polls for the videos it brings."""

from __future__ import annotations

from collections.abc import Callable
from datetime import timedelta
from typing import Any

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.config import Settings
from app.models import Creator, CreatorFetch
from tests.conftest import csrf
from tests.test_feed import add_video
from tests.test_obsession import creator_of, importer  # noqa: F401 (fixture)


def open_creator(client: TestClient, creator_id: int) -> Any:
    response = client.post(f"/api/v1/creators/{creator_id}/fetch", headers=csrf(client))
    assert response.status_code == 200, response.text
    return response.json()


def age(app: FastAPI, creator_id: int, by: timedelta) -> None:
    with app.state.sessionmaker() as db:
        row = db.get(CreatorFetch, creator_id)
        assert row is not None and row.fetched_at is not None
        row.fetched_at = row.fetched_at - by
        db.commit()


def test_opening_a_creator_fetches_more(
    app: FastAPI,
    admin_client: TestClient,
    user_client: TestClient,
    settings: Settings,
    importer: dict[str, Any],  # noqa: F811
) -> None:
    first = add_video(admin_client, settings, "a1", 100)
    other = add_video(admin_client, settings, "b1", 900, creator="nagi")
    andy = creator_of(admin_client, first)
    limit = settings.request_import_limit

    data = open_creator(user_client, andy)
    assert data["status"] == "queued"
    assert data["after"] == max(first, other)
    assert [(i["url"], i["limit"], i["origin"]) for i in importer["imports"]] == [
        ("https://www.youtube.com/@andy_cooks/shorts", limit, "fetch")
    ]
    # Still running: no second fetch.
    assert open_creator(user_client, andy)["status"] == "queued"
    importer["status"] = "done"
    # Done a moment ago: none now either.
    assert open_creator(user_client, andy)["status"] == "recent"
    assert len(importer["imports"]) == 1
    # A while later: twice as deep.
    age(app, andy, timedelta(minutes=11))
    assert open_creator(user_client, andy)["status"] == "queued"
    assert importer["imports"][-1]["limit"] == limit * 2
    # The next day: shallow again (new videos are on top).
    importer["status"] = "done"
    age(app, andy, timedelta(days=2))
    open_creator(user_client, andy)
    assert importer["imports"][-1]["limit"] == limit

    # Polling: the creator's videos registered since `after`, nobody else's.
    after = data["after"]
    new = add_video(admin_client, settings, "a2", 50)
    add_video(admin_client, settings, "b2", 50, creator="nagi")
    response = user_client.get(f"/api/v1/creators/{andy}/fetch?after={after}")
    assert response.status_code == 200, response.text
    polled = response.json()
    assert polled["status"] == "done"
    assert [i["id"] for i in polled["items"]] == [new]
    assert polled["after"] == new
    again = user_client.get(f"/api/v1/creators/{andy}/fetch?after={new}").json()
    assert again["items"] == [] and again["after"] == new


def test_who_can_fetch(
    app: FastAPI,
    admin_client: TestClient,
    user_client: TestClient,
    new_client: Callable[[], TestClient],
    settings: Settings,
    importer: dict[str, Any],  # noqa: F811
) -> None:
    video = add_video(admin_client, settings, "a1", 100)
    andy = creator_of(admin_client, video)
    url = f"/api/v1/creators/{andy}/fetch"
    assert new_client().get(url).status_code == 401  # guests
    missing = user_client.post("/api/v1/creators/9999/fetch", headers=csrf(user_client))
    assert missing.status_code == 404
    with app.state.sessionmaker() as db:
        creator = db.get(Creator, andy)
        assert creator is not None
        creator.is_hidden = True
        db.commit()
    assert user_client.post(url, headers=csrf(user_client)).status_code == 404
    assert user_client.get(url).status_code == 404
    assert importer["imports"] == []


def test_fetch_says_when_there_are_no_more(
    admin_client: TestClient,
    user_client: TestClient,
    settings: Settings,
    importer: dict[str, Any],  # noqa: F811
) -> None:
    andy = creator_of(admin_client, add_video(admin_client, settings, "a1", 100))
    assert open_creator(user_client, andy)["exhausted"] is False
    importer["status"] = "done"

    def poll() -> Any:
        return user_client.get(f"/api/v1/creators/{andy}/fetch?after=0").json()

    importer["job"] = {"new": 4, "found": 30, "max_items": 30}
    assert (poll()["new"], poll()["exhausted"]) == (4, False)
    # Nothing new in a full listing: there may be more further back.
    importer["job"] = {"new": 0, "found": 30, "max_items": 30}
    assert (poll()["new"], poll()["exhausted"]) == (0, False)
    # Nothing new, and the listing ended before the limit: that's all of them.
    importer["job"] = {"new": 0, "found": 12, "max_items": 30}
    assert (poll()["new"], poll()["exhausted"]) == (0, True)
    # Opening again a moment later says so too.
    again = open_creator(user_client, andy)
    assert (again["status"], again["exhausted"]) == ("recent", True)
