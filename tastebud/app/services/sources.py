"""Sources (websites) and building watch URLs from their suffixes."""

from __future__ import annotations

from typing import Any, Literal
from urllib.parse import quote, urlsplit

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import Source


class SourceError(ValueError):
    """A source problem whose message is safe to show."""


def list_sources(db: Session) -> list[Source]:
    return list(db.scalars(select(Source).order_by(Source.name)))


_EDITABLE = (
    "name",
    "base_url",
    "creator_url_suffix",
    "tag_url_suffix",
    "is_enabled",
    "use_proxy",
    "show_links",
    "kind",
    "link_url",
    "api_key",
)


def _name_taken(db: Session, name: str, except_id: int | None = None) -> bool:
    query = select(Source.id).where(func.lower(Source.name) == name.lower())
    if except_id is not None:
        query = query.where(Source.id != except_id)
    return db.scalar(query) is not None


def update_source(db: Session, source: Source, **changes: Any) -> Source:
    """Change any of name, base_url, the creator and tag URL suffixes, enabled, use_proxy.

    None means "leave it". Suffixes are "" (none) or start with / and contain {name}.
    """
    for key, value in changes.items():
        if key not in _EDITABLE:
            raise SourceError(f"{key} can't be changed.")
        if value is None:
            continue
        if isinstance(value, str):
            value = value.strip()
        if key == "name":
            if not value:
                raise SourceError("Enter a name.")
            if _name_taken(db, value, source.id):
                raise SourceError(f"There is already a source called {value}.")
        if key in ("base_url", "link_url"):
            value = value.rstrip("/")
        if key in ("link_url", "api_key") and not value:
            value = None
        if key == "kind" and source.kind in ("watch", "date") and value != source.kind:
            raise SourceError("A Movies and TV or Date ideas source can't change what it imports.")
        setattr(source, key, value)
    db.commit()
    return source


def create_source(
    db: Session,
    *,
    name: str,
    platform: str,
    base_url: str,
    creator_url_suffix: str = "",
    tag_url_suffix: str = "",
    is_enabled: bool = True,
    use_proxy: bool = True,
    show_links: bool = True,
    kind: str = "video",
    link_url: str | None = None,
    api_key: str | None = None,
) -> Source:
    name = name.strip()
    platform = platform.strip().lower()
    if not name:
        raise SourceError("Enter a name.")
    if _name_taken(db, name):
        raise SourceError(f"There is already a source called {name}.")
    if get_source_by_platform(db, platform) is not None:
        raise SourceError(f"There is already a source for {platform}.")
    source = Source(
        name=name,
        platform=platform,
        base_url=base_url.strip().rstrip("/"),
        creator_url_suffix=creator_url_suffix.strip(),
        tag_url_suffix=tag_url_suffix.strip(),
        is_enabled=is_enabled,
        use_proxy=use_proxy,
        show_links=show_links,
        kind=kind,
        link_url=(link_url or "").strip().rstrip("/") or None,
        api_key=(api_key or "").strip() or None,
    )
    db.add(source)
    db.commit()
    return source


def get_source_by_platform(db: Session, platform: str) -> Source | None:
    return db.scalar(select(Source).where(Source.platform == platform))


def build_watch_url(source: Source, kind: Literal["creator", "tag"], name: str) -> str:
    """base_url + suffix, with {name} replaced by the URL-encoded handle or tag."""
    suffix = source.creator_url_suffix if kind == "creator" else source.tag_url_suffix
    if not suffix:
        raise SourceError(
            f"{source.name} has no {kind} URL suffix yet. An admin can set it in Admin > Sources."
        )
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


def bare_host(url: str) -> str:
    host = (urlsplit(url).hostname or "").lower()
    for prefix in ("www.", "m."):
        if host.startswith(prefix):
            host = host[len(prefix) :]
    return host


def source_for_url(db: Session, url: str) -> Source | None:
    """The source whose base URL has the same host (ignoring www. and m.), if any."""
    host = bare_host(url)
    if not host:
        return None
    for source in list_sources(db):
        if source.base_url and bare_host(source.base_url) == host:
            return source
    return None


def watch_label(source: Source, kind: str, name: str) -> str:
    clean = name.strip().lstrip("@#")
    mark = "@" if kind == "creator" else "#"
    return f"{mark}{clean} on {source.name}"


# Short-link hosts that belong to a site, so "no links to it" covers them too.
_HOST_ALIASES: dict[str, tuple[str, ...]] = {"youtube.com": ("youtu.be",)}


def link_hosts(source: Source) -> list[str]:
    """Hosts the app must not link to when the source's links are off (else none).

    Subdomains count too (the front end matches the host or any *.host).
    """
    if source.show_links:
        return []
    host = bare_host(source.base_url or "")
    if not host:
        return []
    return [host, *_HOST_ALIASES.get(host, ())]
