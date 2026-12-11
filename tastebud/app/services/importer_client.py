"""Calls the importer's API (bearer IMPORTER_API_TOKEN) for the admin menu."""

from __future__ import annotations

from typing import Any
from urllib.parse import quote

import httpx


class ImporterError(Exception):
    def __init__(self, status_code: int, detail: str) -> None:
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


class ImporterClient:
    def __init__(
        self,
        base_url: str,
        token: str,
        transport: httpx.BaseTransport | None = None,
        timeout: float = 30.0,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self._token = token
        self.transport = transport
        self.timeout = timeout

    def _request(self, method: str, path: str, **kwargs: Any) -> Any:
        headers = {"Authorization": f"Bearer {self._token}"}
        try:
            with httpx.Client(
                base_url=self.base_url,
                transport=self.transport,
                timeout=self.timeout,
                headers=headers,
            ) as client:
                response = client.request(method, path, **kwargs)
        except httpx.HTTPError as exc:
            raise ImporterError(502, f"Could not reach the importer: {type(exc).__name__}") from exc
        if response.status_code >= 400:
            try:
                detail = response.json().get("detail", response.text)
            except ValueError:
                detail = response.text
            raise ImporterError(response.status_code, str(detail))
        return response.json() if response.content else None

    def status(self) -> dict[str, Any]:
        return self._request("GET", "/api/status")

    def start_import(
        self,
        url: str,
        limit: int | None = None,
        recipe_platform: str | None = None,
        origin: str = "import",
        requested_by: str | None = None,
    ) -> dict[str, Any]:
        """recipe_platform: the URL is on a recipe website (import recipes, not videos).
        origin (import, fetch, follow or obsession) and requested_by are kept with the job
        and its videos, so the app can say what found each one."""
        body: dict[str, Any] = {
            "url": url,
            "limit": limit,
            "origin": origin,
            "requested_by": requested_by,
        }
        if recipe_platform:
            body.update(media="recipe", platform=recipe_platform)
        return self._request("POST", "/api/import", json=body)

    def start_sync(
        self, url: str, platform: str, requested_by: str | None = None
    ) -> dict[str, Any]:
        """Sync a Jellyfin server's movies and series now (CLAUDE.md section 22)."""
        body = {
            "url": url,
            "media": "jellyfin",
            "platform": platform,
            "origin": "sync",
            "requested_by": requested_by,
        }
        return self._request("POST", "/api/import", json=body)

    def start_research(self, body: dict[str, Any]) -> dict[str, Any]:
        """Research date ideas for a place (and dates) with the Claude API."""
        return self._request("POST", "/api/research", json=body)

    def list_jobs(self, limit: int = 50) -> list[dict[str, Any]]:
        return self._request("GET", "/api/jobs", params={"limit": limit})

    def get_job(self, job_id: int) -> dict[str, Any]:
        return self._request("GET", f"/api/jobs/{job_id}")

    def list_watches(self) -> list[dict[str, Any]]:
        return self._request("GET", "/api/watches")

    def create_watch(self, body: dict[str, Any]) -> dict[str, Any]:
        return self._request("POST", "/api/watches", json=body)

    def update_watch(self, watch_id: int, body: dict[str, Any]) -> dict[str, Any]:
        return self._request("PATCH", f"/api/watches/{watch_id}", json=body)

    def delete_watch(self, watch_id: int) -> None:
        self._request("DELETE", f"/api/watches/{watch_id}")

    def check_watch(self, watch_id: int) -> dict[str, Any]:
        return self._request("POST", f"/api/watches/{watch_id}/check")

    def schedule(self) -> dict[str, Any]:
        return self._request("GET", "/api/schedule")

    def reset_cooldown(self, source_key: str) -> None:
        self._request("DELETE", f"/api/cooldowns/{quote(source_key, safe='')}")

    def delete_video_files(self, platform: str, external_id: str) -> dict[str, Any]:
        path = f"/api/videos/{quote(platform, safe='')}/{quote(external_id, safe='')}"
        return self._request("DELETE", path)

    def list_plugins(self) -> dict[str, Any]:
        return self._request("GET", "/api/plugins")

    def upload_plugin(self, name: str, data: bytes) -> dict[str, Any]:
        return self._request(
            "POST",
            "/api/plugins",
            params={"name": name},
            content=data,
            headers={"Content-Type": "application/zip"},
        )

    def delete_plugin(self, name: str) -> None:
        self._request("DELETE", f"/api/plugins/{quote(name, safe='')}")

    def reload_plugins(self) -> dict[str, Any]:
        return self._request("POST", "/api/plugins/reload")
