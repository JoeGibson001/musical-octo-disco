"""Admin endpoints that pass through to the importer API."""

from __future__ import annotations

import json

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.services.importer_client import ImporterClient
from tests.conftest import csrf


@pytest.fixture
def importer_calls(app: FastAPI) -> list[httpx.Request]:
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        if request.url.path == "/api/import":
            body = json.loads(request.content)
            return httpx.Response(202, json={"id": 7, "status": "queued", "url": body["url"]})
        if request.url.path == "/api/jobs":
            return httpx.Response(200, json=[{"id": 7}])
        if request.url.path == "/api/jobs/404":
            return httpx.Response(404, json={"detail": "Job not found."})
        if request.url.path == "/api/status":
            return httpx.Response(500, text="boom")
        if request.url.path == "/api/watches" and request.method == "POST":
            return httpx.Response(201, json={"id": 3, **json.loads(request.content)})
        if request.url.path == "/api/watches/3" and request.method == "DELETE":
            return httpx.Response(204)
        if request.url.path == "/api/plugins" and request.method == "POST":
            if request.content == b"bad":
                return httpx.Response(400, json={"detail": "That isn't a zip file."})
            return httpx.Response(201, json={"plugins": [{"name": request.url.params["name"]}]})
        if request.url.path.startswith("/api/cooldowns/"):
            if request.url.path.endswith("/vimeo.com"):
                return httpx.Response(404, json={"detail": "vimeo.com isn't cooling down."})
            return httpx.Response(204)
        if request.url.path == "/api/watches/3/check":
            return httpx.Response(409, json={"detail": "youtube is cooling down."})
        return httpx.Response(200, json={"id": 7, "log": ""})

    app.state.importer = ImporterClient(
        "http://importer", "importer-api-test-token", transport=httpx.MockTransport(handler)
    )
    return calls


def test_start_import(admin_client: TestClient, importer_calls: list[httpx.Request]) -> None:
    response = admin_client.post(
        "/api/v1/requests/import",
        json={"url": "https://www.youtube.com/@andy_cooks/shorts", "limit": 5},
        headers=csrf(admin_client),
    )
    assert response.status_code == 202
    assert response.json()["id"] == 7
    sent = importer_calls[0]
    assert sent.headers["Authorization"] == "Bearer importer-api-test-token"
    assert json.loads(sent.content) == {
        "url": "https://www.youtube.com/@andy_cooks/shorts",
        "limit": 5,
        "origin": "import",
        "requested_by": "admin",
    }


def test_jobs_passthrough(admin_client: TestClient, importer_calls: list[httpx.Request]) -> None:
    assert admin_client.get("/api/v1/requests/jobs").json() == [{"id": 7}]
    assert admin_client.get("/api/v1/requests/jobs/7").status_code == 200
    missing = admin_client.get("/api/v1/requests/jobs/404")
    assert missing.status_code == 404
    assert "Job not found" in missing.json()["detail"]


def test_importer_errors_become_502(
    admin_client: TestClient, importer_calls: list[httpx.Request]
) -> None:
    assert admin_client.get("/api/v1/admin/importer/status").status_code == 502


def test_unreachable_importer(admin_client: TestClient, app: FastAPI) -> None:
    def down(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("no route")

    app.state.importer = ImporterClient("http://importer", "t", transport=httpx.MockTransport(down))
    response = admin_client.get("/api/v1/requests/jobs")
    assert response.status_code == 502
    assert "Could not reach the importer" in response.json()["detail"]


def test_sources_list(admin_client: TestClient) -> None:
    sources = admin_client.get("/api/v1/admin/sources").json()
    assert [s["platform"] for s in sources] == ["dateideas", "youtube"]


def test_import_rejects_bad_url(admin_client: TestClient) -> None:
    response = admin_client.post(
        "/api/v1/requests/import", json={"url": "file:///etc/passwd"}, headers=csrf(admin_client)
    )
    assert response.status_code == 422


def test_watch_creator_builds_url_from_the_source_suffix(
    admin_client: TestClient, importer_calls: list[httpx.Request]
) -> None:
    youtube = next(
        s for s in admin_client.get("/api/v1/admin/sources").json() if s["platform"] == "youtube"
    )
    response = admin_client.post(
        "/api/v1/requests/watches",
        json={"kind": "creator", "source_id": youtube["id"], "name": "@andy_cooks"},
        headers=csrf(admin_client),
    )
    assert response.status_code == 201, response.text
    sent = json.loads(importer_calls[-1].content)
    assert sent == {
        "kind": "creator",
        "url": "https://www.youtube.com/@andy_cooks/shorts",
        "name": "andy_cooks",
        "platform": "youtube",
        "source_id": youtube["id"],
        "label": "@andy_cooks on YouTube",
        "enabled": True,
    }

    tag = admin_client.post(
        "/api/v1/requests/watches",
        json={"kind": "tag", "source_id": youtube["id"], "name": "#pasta bake"},
        headers=csrf(admin_client),
    )
    assert tag.status_code == 201
    assert json.loads(importer_calls[-1].content)["url"] == (
        "https://www.youtube.com/hashtag/pasta%20bake/shorts"
    )


def test_watch_url_matches_a_source_by_host(
    admin_client: TestClient, importer_calls: list[httpx.Request]
) -> None:
    response = admin_client.post(
        "/api/v1/requests/watches",
        json={"kind": "url", "url": "https://m.youtube.com/playlist?list=PL1"},
        headers=csrf(admin_client),
    )
    assert response.status_code == 201
    sent = json.loads(importer_calls[-1].content)
    assert (sent["platform"], sent["kind"]) == ("youtube", "url")
    other = admin_client.post(
        "/api/v1/requests/watches",
        json={"kind": "url", "url": "https://example.com/feed"},
        headers=csrf(admin_client),
    )
    assert other.status_code == 201
    assert json.loads(importer_calls[-1].content)["platform"] is None


@pytest.mark.parametrize(
    "body",
    [
        {"kind": "creator", "name": "andy"},
        {"kind": "creator", "source_id": 999, "name": "andy"},
        {"kind": "creator", "source_id": 1, "name": "  "},
        {"kind": "url"},
    ],
)
def test_bad_watches_are_refused(
    admin_client: TestClient, importer_calls: list[httpx.Request], body: dict
) -> None:
    response = admin_client.post("/api/v1/requests/watches", json=body, headers=csrf(admin_client))
    assert response.status_code == 400
    assert importer_calls == []


def test_watch_passthrough(admin_client: TestClient, importer_calls: list[httpx.Request]) -> None:
    h = csrf(admin_client)
    assert admin_client.delete("/api/v1/requests/watches/3", headers=h).status_code == 204
    busy = admin_client.post("/api/v1/requests/watches/3/check", headers=h)
    assert busy.status_code == 409
    assert "cooling down" in busy.json()["detail"]
    admin_client.patch("/api/v1/requests/watches/3", json={"enabled": False}, headers=h)
    assert json.loads(importer_calls[-1].content) == {"enabled": False}


def test_watch_rename_and_new_url(
    admin_client: TestClient, importer_calls: list[httpx.Request]
) -> None:
    h = csrf(admin_client)
    path = "/api/v1/requests/watches/3"
    admin_client.patch(path, json={"label": "Pasta"}, headers=h)
    assert json.loads(importer_calls[-1].content) == {"label": "Pasta"}
    # A new URL is matched to its source by host, like a new URL watch.
    url = " https://m.youtube.com/playlist?list=PL2 "
    admin_client.patch(path, json={"url": url.strip(), "label": "Pasta"}, headers=h)
    sent = json.loads(importer_calls[-1].content)
    assert sent["url"] == "https://m.youtube.com/playlist?list=PL2"
    assert (sent["platform"], sent["label"]) == ("youtube", "Pasta")
    assert isinstance(sent["source_id"], int)
    admin_client.patch(path, json={"url": "https://example.com/feed"}, headers=h)
    sent = json.loads(importer_calls[-1].content)
    assert (sent["platform"], sent["source_id"]) == (None, None)
    calls = len(importer_calls)
    bad = admin_client.patch(path, json={"url": "javascript:alert(1)"}, headers=h)
    assert bad.status_code == 422
    assert len(importer_calls) == calls


def test_reset_cooldown(admin_client: TestClient, importer_calls: list[httpx.Request]) -> None:
    h = csrf(admin_client)
    assert admin_client.delete("/api/v1/admin/cooldowns/youtube", headers=h).status_code == 204
    assert importer_calls[-1].method == "DELETE"
    assert importer_calls[-1].url.path == "/api/cooldowns/youtube"
    missing = admin_client.delete("/api/v1/admin/cooldowns/vimeo.com", headers=h)
    assert missing.status_code == 404
    assert "isn't cooling down" in missing.json()["detail"]


def test_plugin_upload_passthrough(
    admin_client: TestClient, importer_calls: list[httpx.Request]
) -> None:
    h = {**csrf(admin_client), "Content-Type": "application/zip"}
    response = admin_client.post(
        "/api/v1/admin/plugins", params={"name": "foo.zip"}, content=b"PK-zip", headers=h
    )
    assert response.status_code == 201
    sent = importer_calls[-1]
    assert (sent.method, sent.url.path, sent.url.params["name"]) == (
        "POST",
        "/api/plugins",
        "foo.zip",
    )
    assert sent.content == b"PK-zip"
    assert sent.headers["Content-Type"] == "application/zip"

    bad = admin_client.post(
        "/api/v1/admin/plugins", params={"name": "foo.zip"}, content=b"bad", headers=h
    )
    assert bad.status_code == 400
    assert bad.json()["detail"] == "Importer: That isn't a zip file."

    assert admin_client.delete("/api/v1/admin/plugins/foo", headers=h).status_code == 204
    assert importer_calls[-1].url.path == "/api/plugins/foo"
    assert admin_client.post("/api/v1/admin/plugins/reload", headers=h).status_code == 202


def test_plugin_upload_size_limit(
    admin_client: TestClient, importer_calls: list[httpx.Request], monkeypatch
) -> None:
    from app.routers import admin

    monkeypatch.setattr(admin, "MAX_PLUGIN_BYTES", 10)
    response = admin_client.post(
        "/api/v1/admin/plugins",
        params={"name": "foo.zip"},
        content=b"x" * 100,
        headers=csrf(admin_client),
    )
    assert response.status_code == 413
    assert importer_calls == []
