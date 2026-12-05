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
        return httpx.Response(200, json={"id": 7, "log": ""})

    app.state.importer = ImporterClient(
        "http://importer", "importer-api-test-token", transport=httpx.MockTransport(handler)
    )
    return calls


def test_start_import(admin_client: TestClient, importer_calls: list[httpx.Request]) -> None:
    response = admin_client.post(
        "/api/v1/admin/import",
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
    }


def test_jobs_passthrough(admin_client: TestClient, importer_calls: list[httpx.Request]) -> None:
    assert admin_client.get("/api/v1/admin/jobs").json() == [{"id": 7}]
    assert admin_client.get("/api/v1/admin/jobs/7").status_code == 200
    missing = admin_client.get("/api/v1/admin/jobs/404")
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
    response = admin_client.get("/api/v1/admin/jobs")
    assert response.status_code == 502
    assert "Could not reach the importer" in response.json()["detail"]


def test_sources_list(admin_client: TestClient) -> None:
    sources = admin_client.get("/api/v1/admin/sources").json()
    assert [s["platform"] for s in sources] == ["youtube"]


def test_import_rejects_bad_url(admin_client: TestClient) -> None:
    response = admin_client.post(
        "/api/v1/admin/import", json={"url": "file:///etc/passwd"}, headers=csrf(admin_client)
    )
    assert response.status_code == 422
