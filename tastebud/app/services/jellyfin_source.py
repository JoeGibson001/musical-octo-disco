"""The Movies and TV source, set up from .env for now (Joe, 11 Dec 2026):
JELLYFIN_URL (where the importer reaches the server), JELLYFIN_API_KEY and, optionally,
JELLYFIN_LINK_URL (where phones open items). CLAUDE.md section 22."""

from __future__ import annotations

import logging

from sqlalchemy.orm import Session

from app.config import Settings
from app.models import Source
from app.services import sources
from app.services.importer_client import ImporterClient

log = logging.getLogger(__name__)

PLATFORM = "jellyfin"
NAME = "Movies & TV"
MEDIA = "jellyfin"


def ensure_source(db: Session, settings: Settings) -> Source | None:
    """Create or update the Jellyfin source from .env. Nothing without JELLYFIN_URL."""
    url = settings.jellyfin_url.rstrip("/")
    if not url:
        return None
    link = settings.jellyfin_link_url.rstrip("/") or None
    source = sources.get_source_by_platform(db, PLATFORM)
    if source is None:
        source = Source(
            name=NAME,
            platform=PLATFORM,
            base_url=url,
            creator_url_suffix="",
            tag_url_suffix="",
            is_enabled=True,
            use_proxy=False,  # usually on the LAN; the admin page can turn it on
            show_links=True,
            kind="watch",
            link_url=link,
        )
        db.add(source)
    elif source.kind == "watch":
        source.base_url = url
        source.link_url = link
    db.commit()
    return source


def is_env_source(source: Source, settings: Settings) -> bool:
    return source.platform == PLATFORM and bool(settings.jellyfin_url)


def api_key_for(source: Source, settings: Settings) -> str | None:
    if is_env_source(source, settings):
        return settings.jellyfin_api_key or None
    return source.api_key


def ensure_watch(importer: ImporterClient, source: Source) -> dict:
    """The importer watch that syncs this server once a day (made if missing)."""
    watches = importer.list_watches()
    watch = next(
        (w for w in watches if w.get("media") == MEDIA and w.get("platform") == source.platform),
        None,
    )
    if watch is None:
        return importer.create_watch(
            {
                "kind": "url",
                "media": MEDIA,
                "url": source.base_url,
                "platform": source.platform,
                "source_id": source.id,
                "label": f"Jellyfin: {source.name}",
            }
        )
    if watch.get("url") != source.base_url:
        return importer.update_watch(
            watch["id"],
            {"url": source.base_url, "platform": source.platform, "source_id": source.id},
        )
    return watch
