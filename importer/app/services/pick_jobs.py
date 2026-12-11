"""Picks jobs: the JobRunner's side for Movies and TV (a Jellyfin sync) and Date ideas
(a Claude research run). CLAUDE.md section 22."""

from __future__ import annotations

import hashlib
import json
import os
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx
from sqlalchemy.orm import Session

from app.config import Settings
from app.db import utcnow
from app.models import Job
from app.services import avatars, date_research, jellyfin, metadata
from app.services.downloader import LogFn
from app.services.tastebud_client import TastebudError

JellyfinFactory = Callable[[str, str, Settings], jellyfin.JellyfinClient]
ResearcherFactory = Callable[[Settings], date_research.Researcher]
ImageFetcher = Callable[[str, Settings], bytes]
POSTER_SIDE = 600
IDEA_SIDE = 900
MAX_IDEA_IMAGE = 6 * 1024 * 1024


def default_jellyfin(base_url: str, api_key: str, settings: Settings) -> jellyfin.JellyfinClient:
    return jellyfin.JellyfinClient(base_url, api_key, settings.proxy_url)


def fetch_image(url: str, settings: Settings) -> bytes:
    """A picture of a date idea, through the proxy (when set)."""
    with httpx.Client(
        proxy=settings.proxy_url or None,
        trust_env=False,
        timeout=20,
        follow_redirects=True,
        headers={"User-Agent": "Tastebud (self-hosted recipe and date app)"},
    ) as client:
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
        write_log(f"Researching date ideas in {params['place']}{when}.")
        db.commit()
        result = self.researcher_factory(settings)(params, write_log)
        job.found = len(result.ideas)
        root = self.settings.media_dir
        for idea in result.ideas:
            external_id = date_research.idea_id(area_key, idea["title"])
            paths = metadata.media_paths(platform, external_id)
            thumb = root / paths.thumb
            has_thumb = thumb.is_file()
            if not has_thumb and idea.get("image_url"):
                try:
                    data = self.image_fetcher(idea["image_url"], settings)
                    self._save_jpeg(job, data, thumb, IDEA_SIDE)
                    has_thumb = True
                except Exception:
                    pass  # many found image links don't work; the card does without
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
        db.commit()
