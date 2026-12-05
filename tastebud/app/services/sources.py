"""Sources (websites) and building watch URLs from their suffixes."""

from __future__ import annotations

from typing import Literal
from urllib.parse import quote, urlsplit

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Source


class SourceError(ValueError):
    """A source problem whose message is safe to show."""


def list_sources(db: Session) -> list[Source]:
    return list(db.scalars(select(Source).order_by(Source.name)))


def get_source_by_platform(db: Session, platform: str) -> Source | None:
    return db.scalar(select(Source).where(Source.platform == platform))


def build_watch_url(source: Source, kind: Literal["creator", "tag"], name: str) -> str:
    """base_url + suffix, with {name} replaced by the URL-encoded handle or tag."""
    suffix = source.creator_url_suffix if kind == "creator" else source.tag_url_suffix
    if not suffix:
        raise SourceError(f"{source.name} has no {kind} URL suffix.")
    if "{name}" not in suffix:
        raise SourceError(f"The {kind} URL suffix for {source.name} has no {{name}}.")
    clean = name.strip().lstrip("@#" if kind == "creator" else "#").strip()
    if not clean:
        raise SourceError(f"Enter a {kind} name.")
    return source.base_url.rstrip("/") + suffix.replace("{name}", quote(clean, safe=""))


def ensure_source(db: Session, platform: str, example_url: str) -> Source:
    """The source for a platform, creating one (no suffixes) the first time it is seen."""
    source = get_source_by_platform(db, platform)
    if source is not None:
        return source
    parts = urlsplit(example_url)
    base_url = f"{parts.scheme}://{parts.netloc}" if parts.scheme and parts.netloc else ""
    name = platform.replace("_", " ").title()
    if db.scalar(select(Source).where(Source.name == name)) is not None:
        name = f"{name} ({platform})"
    source = Source(name=name, platform=platform, base_url=base_url, is_enabled=True)
    db.add(source)
    db.flush()
    return source
