"""Calls tastebud's /internal API (bearer IMPORTER_TOKEN)."""

from __future__ import annotations

import time
from typing import Any

import httpx


class TastebudError(RuntimeError):
    pass


class TastebudClient:
    def __init__(
        self,
        base_url: str,
        token: str,
        transport: httpx.BaseTransport | None = None,
        retries: int = 3,
        backoff: float = 1.0,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self._token = token
        self.transport = transport
        self.retries = retries
        self.backoff = backoff

    def _post(self, path: str, body: dict[str, Any]) -> dict[str, Any]:
        last_error = ""
        for attempt in range(self.retries):
            try:
                with httpx.Client(
                    trust_env=False,  # tastebud is on the compose network, never via the proxy
                    base_url=self.base_url,
                    transport=self.transport,
                    timeout=30,
                    headers={"Authorization": f"Bearer {self._token}"},
                ) as client:
                    response = client.post(path, json=body)
            except httpx.HTTPError as exc:
                last_error = f"{type(exc).__name__}: {exc}"
            else:
                if response.status_code < 400:
                    return response.json()
                last_error = f"HTTP {response.status_code}: {response.text[:300]}"
                if response.status_code < 500:
                    break  # a client error won't fix itself
            if attempt + 1 < self.retries:
                time.sleep(self.backoff * (attempt + 1))
        raise TastebudError(f"tastebud {path} failed: {last_error}")

    def _get(self, path: str) -> Any:
        try:
            with httpx.Client(
                trust_env=False,
                base_url=self.base_url,
                transport=self.transport,
                timeout=10,
                headers={"Authorization": f"Bearer {self._token}"},
            ) as client:
                response = client.get(path)
                response.raise_for_status()
                return response.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise TastebudError(f"tastebud {path} failed: {type(exc).__name__}") from None

    def list_sources(self) -> list[dict[str, Any]]:
        """Sources with their base URL and whether the importer should use the proxy."""
        return self._get("/internal/sources")

    def register_video(self, payload: dict[str, Any]) -> dict[str, Any]:
        return self._post("/internal/videos", payload)

    def update_metrics(self, items: list[dict[str, Any]]) -> dict[str, Any]:
        return self._post("/internal/metrics", {"items": items})

    def set_creator_avatar(self, platform: str, creator: dict[str, Any]) -> dict[str, Any]:
        """A profile picture for a creator registered earlier (creator includes avatar_path)."""
        return self._post("/internal/creators/avatar", {"platform": platform, "creator": creator})

    def set_thumbs(self, items: list[dict[str, str]]) -> dict[str, Any]:
        """Thumbnails made for videos that had none (platform, external_id, thumb_path)."""
        return self._post("/internal/thumbs", {"items": items})

    def set_fingerprints(self, items: list[dict[str, str]]) -> dict[str, Any]:
        """Fingerprints of earlier downloads (platform, external_id, fingerprint)."""
        return self._post("/internal/fingerprints", {"items": items})

    def set_origins(self, items: list[dict[str, Any]]) -> dict[str, Any]:
        """Which job found videos registered before that was recorded (platform,
        external_id, job_id, kind, label, by, watch_id)."""
        return self._post("/internal/origins", {"items": items})

    def source_credentials(self, platform: str) -> dict[str, Any]:
        """A Jellyfin source's server URL, link URL and API key."""
        return self._get(f"/internal/sources/{platform}/credentials")

    def register_pick(self, payload: dict[str, Any]) -> dict[str, Any]:
        """A movie or series, or a date idea (CLAUDE.md section 22)."""
        return self._post("/internal/picks", payload)

    def picks_present(self, platform: str, external_ids: list[str]) -> dict[str, Any]:
        return self._post(
            "/internal/picks/present", {"platform": platform, "external_ids": external_ids}
        )

    def register_recipe(self, payload: dict[str, Any]) -> dict[str, Any]:
        return self._post("/internal/recipes", payload)

    def update_recipe_metrics(self, items: list[dict[str, Any]]) -> dict[str, Any]:
        """Fresh ratings and comment counts (platform, external_id, metrics, fetched_at)."""
        return self._post("/internal/recipes/metrics", {"items": items})
