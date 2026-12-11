"""Picks jobs: the JobRunner's side for Movies and TV (a Jellyfin sync) and Date ideas
(a Claude research run). CLAUDE.md section 22."""

from __future__ import annotations

import hashlib
import html as htmllib
import ipaddress
import json
import os
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any
from urllib.parse import urljoin, urlsplit

import httpx
from sqlalchemy.orm import Session

from app.config import Settings
from app.db import utcnow
from app.models import Job
from app.services import avatars, claude_budget, date_research, jellyfin, metadata, netguard
from app.services.downloader import LogFn
from app.services.tastebud_client import TastebudError

JellyfinFactory = Callable[[str, str, Settings], jellyfin.JellyfinClient]
ResearcherFactory = Callable[[Settings], date_research.Researcher]
ImageFetcher = Callable[[str, Settings], bytes]
PageFetcher = Callable[[str, Settings], str]
POSTER_SIDE = 600
IDEA_SIDE = 900
MAX_IDEA_IMAGE = 6 * 1024 * 1024
MAX_PAGE = 3 * 1024 * 1024
USER_AGENT = "Tastebud (self-hosted recipe and date app)"
# The page's own preview picture, best first.
_IMAGE_KEYS = (
    "og:image:secure_url",
    "og:image",
    "og:image:url",
    "twitter:image",
    "twitter:image:src",
)
_META = re.compile(r"<meta\b[^>]*>", re.IGNORECASE)
_ATTR = re.compile(r"""([a-zA-Z:_-]+)\s*=\s*(?:"([^"]*)"|'([^']*)')""")


def default_jellyfin(base_url: str, api_key: str, settings: Settings) -> jellyfin.JellyfinClient:
    return jellyfin.JellyfinClient(base_url, api_key, settings.proxy_url)


def monthly_cap(params: dict[str, Any], settings: Settings) -> float:
    """The cap tastebud sent with the request (its admin setting), else the importer's own."""
    cap = params.get("monthly_cap")
    return float(cap) if cap is not None else settings.claude_monthly_cap


def is_public_url(url: str) -> bool:
    """Date idea links come from the web, so they may only point at the public internet:
    never at the LAN, the server itself or another container (also checked on redirects)."""
    parts = urlsplit(url)
    host = (parts.hostname or "").rstrip(".").lower()
    if parts.scheme not in ("http", "https") or not host or netguard.is_internal_name(host):
        return False
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return not host.endswith((".local", ".lan", ".home", ".internal", ".home.arpa"))
    return address.is_global


def _check_request(request: httpx.Request) -> None:
    if not is_public_url(str(request.url)):
        raise ValueError("not a public address")


def _web_client(settings: Settings) -> httpx.Client:
    return httpx.Client(
        proxy=settings.proxy_url or None,
        trust_env=False,
        timeout=20,
        follow_redirects=True,
        headers={"User-Agent": USER_AGENT},
        event_hooks={"request": [_check_request]},
    )


def fetch_page(url: str, settings: Settings) -> str:
    """A date idea's web page (HTML only), to find its preview picture."""
    with _web_client(settings) as client:
        response = client.get(url)
    response.raise_for_status()
    if "html" not in response.headers.get("content-type", ""):
        raise ValueError("not a web page")
    return response.content[:MAX_PAGE].decode(response.encoding or "utf-8", "replace")


def page_image(page: str, base_url: str) -> str | None:
    """The picture a page shows when it's shared (og:image, twitter:image), if any."""
    found: dict[str, str] = {}
    for tag in _META.findall(page):
        attrs = {m.group(1).lower(): m.group(2) or m.group(3) or "" for m in _ATTR.finditer(tag)}
        key = (attrs.get("property") or attrs.get("name") or "").lower()
        content = htmllib.unescape(attrs.get("content", "")).strip()
        if key in _IMAGE_KEYS and content and key not in found:
            found[key] = content
    for key in _IMAGE_KEYS:
        if key in found:
            url = urljoin(base_url, found[key])
            if is_public_url(url):
                return url
    return None


def fetch_image(url: str, settings: Settings) -> bytes:
    """A picture of a date idea, through the proxy (when set)."""
    with _web_client(settings) as client:
        response = client.get(url)
    response.raise_for_status()
    if not response.headers.get("content-type", "").startswith("image/"):
        raise ValueError("not an image")
    if len(response.content) > MAX_IDEA_IMAGE:
        raise ValueError("image too big")
    return response.content


def _digest(payload: dict[str, Any]) -> str:
    return hashlib.sha1(json.dumps(payload, sort_keys=True, default=str).encode()).hexdigest()


class PickJobsMixin:
    """Mixed into JobRunner: uses its settings and client."""

    settings: Settings
    client: Any
    jellyfin_factory: JellyfinFactory
    researcher_factory: ResearcherFactory
    image_fetcher: ImageFetcher
    page_fetcher: PageFetcher

    def _save_jpeg(self, job: Job, data: bytes, target: Path, side: int) -> None:
        workdir = self.settings.incoming_dir / f"job{job.id}"
        workdir.mkdir(parents=True, exist_ok=True)
        raw = workdir / "picture.img"
        staging = workdir / "picture.jpg"
        try:
            raw.write_bytes(data)
            avatars.to_jpeg(raw, staging, side)
            target.parent.mkdir(parents=True, exist_ok=True)
            os.replace(staging, target)
        finally:
            raw.unlink(missing_ok=True)
            staging.unlink(missing_ok=True)

    # --- Jellyfin ----------------------------------------------------------------------

    def _run_jellyfin(self, db: Session, job: Job, settings: Settings, write_log: LogFn) -> None:
        platform = job.platform or "jellyfin"
        try:
            creds = self.client.source_credentials(platform)
        except TastebudError as exc:
            raise RuntimeError(f"Couldn't get the Jellyfin settings from tastebud: {exc}") from None
        if not creds.get("api_key"):
            raise RuntimeError(
                "This Jellyfin source has no API key yet (add it on the admin page)."
            )
        root = self.settings.media_dir
        ids: list[str] = []
        with self.jellyfin_factory(creds["base_url"], creds["api_key"], settings) as server:
            info = server.server_info()
            server_id = str(info["Id"])
            write_log(
                f"Jellyfin {info.get('ServerName') or ''} {info.get('Version') or ''}".strip()
            )
            for item in server.items():
                if not item.get("Id"):
                    continue
                job.found += 1
                item_id = str(item["Id"])
                ids.append(item_id)
                paths = metadata.media_paths(platform, item_id)
                thumb = root / paths.thumb
                old = metadata.read_metadata(root, paths.metadata) or {}
                tag = jellyfin.image_tag(item)
                have_thumb = thumb.is_file()
                if tag and (not have_thumb or (old.get("tastebud") or {}).get("image_tag") != tag):
                    try:
                        self._save_jpeg(job, server.poster(item_id), thumb, POSTER_SIDE)
                        have_thumb = True
                    except Exception as exc:
                        write_log(f"No poster for {item.get('Name')}: {exc}")
                payload = jellyfin.item_payload(
                    item,
                    platform=platform,
                    link_url=creds.get("link_url") or creds["base_url"],
                    server_id=server_id,
                    thumb_path=paths.thumb if have_thumb else None,
                    metadata_path=paths.metadata,
                )
                digest = _digest(payload)
                if (old.get("tastebud") or {}).get("payload") == digest:
                    job.skipped += 1
                    continue
                try:
                    result = self.client.register_pick(payload)
                except TastebudError as exc:
                    job.failed += 1
                    write_log(f"Couldn't add {item.get('Name')}: {exc}")
                    continue
                if result.get("created"):
                    job.new += 1
                else:
                    job.metrics_updated += 1
                metadata.write_metadata(
                    root,
                    paths.metadata,
                    item,
                    {
                        "job_id": job.id,
                        "synced_at": utcnow().isoformat(),
                        "image_tag": tag,
                        "payload": digest,
                    },
                )
                if job.found % 50 == 0:
                    db.commit()
        write_log(f"Found {job.found} movie(s) and series.")
        if job.failed == 0:
            gone = self.client.picks_present(platform, ids)
            if gone.get("gone") or gone.get("back"):
                write_log(
                    f"{gone.get('gone', 0)} gone from the server, {gone.get('back', 0)} back."
                )

    # --- date ideas --------------------------------------------------------------------

    def _run_research(self, db: Session, job: Job, settings: Settings, write_log: LogFn) -> None:
        params = json.loads(job.params or "{}")
        platform = job.platform or params.get("platform") or "dateideas"
        area_key = params["area_key"]
        when = (
            f" for {params['starts_on']} to {params['ends_on']}" if params.get("starts_on") else ""
        )
        cap = monthly_cap(params, settings)
        claude_budget.check(db, cap)  # a run queued before the budget ran out
        write_log(f"Researching date ideas in {params['place']}{when}.")
        db.commit()
        try:
            result = self.researcher_factory(settings)(params, write_log)
        except date_research.ResearchError as exc:
            job.cost_usd = exc.cost
            db.commit()
            raise
        job.cost_usd = result.cost
        db.commit()
        write_log(f"This month: US${claude_budget.month_spend(db):.2f} of the US${cap:g} budget.")
        job.found = len(result.ideas)
        photos = 0
        root = self.settings.media_dir
        for idea in result.ideas:
            external_id = date_research.idea_id(area_key, idea["title"])
            paths = metadata.media_paths(platform, external_id)
            thumb = root / paths.thumb
            has_thumb = thumb.is_file() or self._idea_photo(job, idea, settings, thumb)
            photos += has_thumb
            payload = date_research.idea_payload(
                idea,
                platform=platform,
                area_key=area_key,
                thumb_path=paths.thumb if has_thumb else None,
                metadata_path=paths.metadata,
            )
            try:
                registered = self.client.register_pick(payload)
            except TastebudError as exc:
                job.failed += 1
                write_log(f"Couldn't add {idea['title']}: {exc}")
                continue
            if registered.get("created"):
                job.new += 1
            else:
                job.skipped += 1
            metadata.write_metadata(
                root,
                paths.metadata,
                {"idea": idea, "place": params["place"], "area_key": area_key},
                {
                    "job_id": job.id,
                    "researched_at": utcnow().isoformat(),
                    "model": settings.claude_model,
                    "trip": [params.get("starts_on"), params.get("ends_on")],
                },
            )
        if result.ideas:
            write_log(f"Photos for {photos} of {len(result.ideas)} idea(s).")
        db.commit()

    def _idea_photo(self, job: Job, idea: dict[str, Any], settings: Settings, thumb: Path) -> bool:
        """The photo Claude found, else the preview picture on the idea's own page."""
        image_url = idea.get("image_url") or ""
        if image_url and self._save_photo(job, image_url, settings, thumb):
            return True
        page_url = idea.get("url") or ""
        if not page_url or not is_public_url(page_url):
            return False
        try:
            found = page_image(self.page_fetcher(page_url, settings), page_url)
        except Exception:
            return False  # many pages refuse robots; the card does without
        return bool(found and found != image_url and self._save_photo(job, found, settings, thumb))

    def _save_photo(self, job: Job, url: str, settings: Settings, thumb: Path) -> bool:
        if not is_public_url(url):
            return False
        try:
            self._save_jpeg(job, self.image_fetcher(url, settings), thumb, IDEA_SIDE)
        except Exception:
            return False
        return True
