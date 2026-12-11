"""Jellyfin: list a server's movies and series for Tastebud's Movies and TV picks
(CLAUDE.md section 22). The server URL and API key come from tastebud
(GET /internal/sources/{platform}/credentials); the key is never logged."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any
from urllib.parse import quote

import httpx

PAGE = 200
MAX_ITEMS = 50_000
MAX_IMAGE_BYTES = 8 * 1024 * 1024
POSTER_WIDTH = 600
FIELDS = (
    "Overview,Genres,ProductionYear,CommunityRating,OfficialRating,RunTimeTicks,"
    "DateCreated,PremiereDate,EndDate,Status,Studios,ProviderIds"
)
TICKS_PER_MINUTE = 600_000_000


class JellyfinError(RuntimeError):
    pass


class JellyfinClient:
    def __init__(
        self,
        base_url: str,
        api_key: str,
        proxy_url: str = "",
        transport: httpx.BaseTransport | None = None,
        timeout: float = 30.0,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self._api_key = api_key
        self._client = httpx.Client(
            base_url=self.base_url,
            proxy=proxy_url or None,
            transport=transport,
            trust_env=False,
            timeout=timeout,
            headers={
                "Authorization": (
                    'MediaBrowser Client="Tastebud", Device="Tastebud importer", '
                    f'DeviceId="tastebud-importer", Version="1", Token="{api_key}"'
                ),
                "Accept": "application/json",
            },
        )
        self._user_id: str | None = None

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> JellyfinClient:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def _get(self, path: str, **params: Any) -> Any:
        try:
            response = self._client.get(path, params=params or None)
        except httpx.HTTPError as exc:
            raise JellyfinError(f"Could not reach Jellyfin: {type(exc).__name__}") from None
        if response.status_code in (401, 403):
            raise JellyfinError("Jellyfin refused the API key (check it on the admin page).")
        if response.status_code >= 400:
            raise JellyfinError(f"Jellyfin {path}: HTTP {response.status_code}")
        try:
            return response.json()
        except ValueError:
            raise JellyfinError(f"Jellyfin {path} didn't answer with JSON.") from None

    def server_info(self) -> dict[str, Any]:
        info = self._get("/System/Info/Public")
        if not isinstance(info, dict) or not info.get("Id"):
            raise JellyfinError("That doesn't look like a Jellyfin server.")
        return info

    def _items_path(self) -> str:
        """Newer servers list every item for an API key at /Items; older ones need a
        user, so the first administrator's library is used."""
        if self._user_id is not None:
            return f"/Users/{quote(self._user_id)}/Items"
        try:
            self._get("/Items", Limit=1, Recursive="true", IncludeItemTypes="Movie")
            return "/Items"
        except JellyfinError as exc:
            if "API key" in str(exc):
                raise
        users = self._get("/Users")
        admins = [u for u in users or [] if (u.get("Policy") or {}).get("IsAdministrator")]
        if not admins and not users:
            raise JellyfinError("Jellyfin has no users to list the library with.")
        self._user_id = str((admins or users)[0]["Id"])
        return f"/Users/{quote(self._user_id)}/Items"

    def items(self) -> Iterator[dict[str, Any]]:
        """Every movie and series, a page at a time."""
        path = self._items_path()
        start = 0
        while start < MAX_ITEMS:
            page = self._get(
                path,
                IncludeItemTypes="Movie,Series",
                Recursive="true",
                Fields=FIELDS,
                SortBy="SortName",
                StartIndex=start,
                Limit=PAGE,
                EnableImageTypes="Primary",
                ImageTypeLimit=1,
            )
            rows = page.get("Items") or [] if isinstance(page, dict) else []
            yield from rows
            total = page.get("TotalRecordCount") if isinstance(page, dict) else None
            start += len(rows)
            if not rows or len(rows) < PAGE or (isinstance(total, int) and start >= total):
                return

    def poster(self, item_id: str) -> bytes:
        try:
            response = self._client.get(
                f"/Items/{quote(item_id)}/Images/Primary",
                params={"maxWidth": POSTER_WIDTH, "quality": 85},
            )
        except httpx.HTTPError as exc:
            raise JellyfinError(f"Poster: {type(exc).__name__}") from None
        if response.status_code >= 400:
            raise JellyfinError(f"Poster: HTTP {response.status_code}")
        if len(response.content) > MAX_IMAGE_BYTES:
            raise JellyfinError("Poster too big.")
        return response.content


def _year(value: Any) -> int | None:
    if isinstance(value, str) and len(value) >= 4 and value[:4].isdigit():
        return int(value[:4])
    return None


def item_payload(
    item: dict[str, Any],
    *,
    platform: str,
    link_url: str,
    server_id: str,
    thumb_path: str | None,
    metadata_path: str,
) -> dict[str, Any]:
    """What tastebud's POST /internal/picks takes, for one movie or series."""
    item_id = str(item["Id"])
    kind = "Series" if item.get("Type") == "Series" else "Movie"
    year = item.get("ProductionYear") or _year(item.get("PremiereDate"))
    ticks = item.get("RunTimeTicks")
    runtime = round(ticks / TICKS_PER_MINUTE) if isinstance(ticks, int) and ticks > 0 else None
    end_year = _year(item.get("EndDate")) if kind == "Series" else None
    genres = [g for g in item.get("Genres") or [] if isinstance(g, str)]
    rating = item.get("CommunityRating")
    info = {
        "type": kind.lower(),
        "year": year,
        "end_year": end_year,
        "series_status": item.get("Status") if kind == "Series" else None,
        "runtime_min": runtime,
        "community_rating": rating,
        "official_rating": item.get("OfficialRating"),
        "genres": genres,
        "studios": [s.get("Name") for s in item.get("Studios") or [] if s.get("Name")][:3],
        "date_added": item.get("DateCreated"),
    }
    subtitle = kind if not year else f"{kind}, {year}"
    url = f"{link_url.rstrip('/')}/web/#/details?id={quote(item_id)}&serverId={quote(server_id)}"
    return {
        "platform": platform,
        "external_id": item_id,
        "kind": "watch",
        "title": (item.get("Name") or "Untitled")[:2000],
        "subtitle": subtitle,
        "description": item.get("Overview") or "",
        "url": url,
        "thumb_path": thumb_path,
        "metadata_path": metadata_path,
        "info": {k: v for k, v in info.items() if v not in (None, [], "")},
        "tags": [g.lower() for g in genres][:10],
        "rating": float(rating) if isinstance(rating, int | float) else None,
    }


def image_tag(item: dict[str, Any]) -> str | None:
    tags = item.get("ImageTags") or {}
    tag = tags.get("Primary") if isinstance(tags, dict) else None
    return str(tag) if tag else None
