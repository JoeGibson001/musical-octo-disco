"""Turning yt-dlp info dicts into tags, creators, metrics, paths and metadata JSON."""

from __future__ import annotations

import json
import os
import re
import tempfile
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

# A hashtag starts after whitespace or punctuation, not inside a word, entity or URL.
HASHTAG_RE = re.compile(r"(?<![\w&/])#(\w[\w-]{0,98})", re.UNICODE)
_UNSAFE_ID = re.compile(r"[^A-Za-z0-9_.-]")
METRIC_FIELDS = ("view_count", "like_count", "comment_count", "repost_count")


def platform_of(info: dict[str, Any]) -> str:
    """yt-dlp extractor key, lowercased: 'Youtube' -> 'youtube'."""
    key = info.get("extractor_key") or info.get("ie_key") or info.get("extractor") or "unknown"
    return re.sub(r"[^a-z0-9_]", "_", str(key).lower())[:64] or "unknown"


def safe_id(external_id: str) -> str:
    """A filesystem-safe version of a video id."""
    return _UNSAFE_ID.sub("_", external_id).strip(".")[:200] or "video"


@dataclass(frozen=True)
class MediaPaths:
    """Paths relative to the media root (what tastebud stores)."""

    video: str
    thumb: str
    metadata: str


def media_paths(platform: str, external_id: str) -> MediaPaths:
    sid = safe_id(external_id)
    return MediaPaths(
        video=f"videos/{platform}/{sid}.mp4",
        thumb=f"thumbs/{platform}/{sid}.jpg",
        metadata=f"metadata/{platform}/{sid}.json",
    )


def _normalise_tags(raw: Iterable[str]) -> list[str]:
    seen: dict[str, None] = {}
    for item in raw:
        tag = " ".join(str(item).strip().lstrip("#").split()).lower()[:100].strip()
        if tag:
            seen.setdefault(tag, None)
    return list(seen)


def hashtags(text: str | None) -> list[str]:
    return HASHTAG_RE.findall(text or "")


def extract_tags(info: dict[str, Any]) -> list[str]:
    """yt-dlp tags + categories + #hashtags in the title and description."""
    raw: list[str] = []
    raw += list(info.get("tags") or [])
    raw += list(info.get("categories") or [])
    raw += hashtags(info.get("title"))
    raw += hashtags(info.get("description"))
    return _normalise_tags(raw)


def creator_from_info(info: dict[str, Any]) -> dict[str, Any] | None:
    handle = info.get("uploader_id") or info.get("channel_handle")
    if isinstance(handle, str) and handle.startswith("@"):
        handle = handle[1:]
    elif isinstance(handle, str) and handle.startswith("UC") and len(handle) == 24:
        handle = None  # a channel id, not a handle
    name = info.get("channel") or info.get("uploader") or handle
    if not name:
        return None
    return {
        "name": str(name)[:255],
        "handle": handle,
        "external_id": info.get("channel_id") or info.get("uploader_id"),
        "url": info.get("channel_url") or info.get("uploader_url"),
        "follower_count": _int(info.get("channel_follower_count")),
    }


def _int(value: Any) -> int | None:
    try:
        return int(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def metrics_from_info(info: dict[str, Any]) -> dict[str, int | None]:
    return {field: _int(info.get(field)) for field in METRIC_FIELDS}


def has_metrics(metrics: dict[str, int | None]) -> bool:
    return any(v is not None for v in metrics.values())


def published_at(info: dict[str, Any]) -> datetime | None:
    timestamp = info.get("timestamp") or info.get("release_timestamp")
    if timestamp:
        try:
            return datetime.fromtimestamp(float(timestamp), UTC)
        except (OverflowError, OSError, ValueError):
            pass
    date = info.get("upload_date") or info.get("release_date")
    if isinstance(date, str) and len(date) == 8 and date.isdigit():
        return datetime.strptime(date, "%Y%m%d").replace(tzinfo=UTC)
    return None


def _creator_with_avatar(info: dict[str, Any]) -> dict[str, Any] | None:
    creator = creator_from_info(info)
    if creator is not None and info.get("_tastebud_avatar"):
        creator["avatar_path"] = info["_tastebud_avatar"]
    return creator


def build_registration(
    info: dict[str, Any], paths: MediaPaths, platform: str, external_id: str
) -> dict[str, Any]:
    """The body for tastebud's POST /internal/videos."""
    published = published_at(info)
    return {
        "platform": platform,
        "external_id": external_id,
        "title": (info.get("title") or "")[:1024],
        "description": info.get("description") or "",
        "original_url": info.get("webpage_url") or info.get("original_url") or "",
        "creator": _creator_with_avatar(info),
        "tags": extract_tags(info),
        "duration_s": info.get("duration"),
        "width": _int(info.get("width")),
        "height": _int(info.get("height")),
        "file_path": paths.video,
        "thumb_path": paths.thumb if info.get("_tastebud_has_thumb", True) else None,
        "metadata_path": paths.metadata,
        "published_at": published.isoformat() if published else None,
        # Which job found it and why it ran (watch, follow, fetch, import, obsession).
        "found_by": info.get("_tastebud_found_by"),
        # For spotting reposts (transcode.fingerprint).
        "fingerprint": info.get("_tastebud_fingerprint") or None,
        "metrics": {
            **metrics_from_info(info),
            "fetched_at": info.get("_tastebud_fetched_at") or datetime.now(UTC).isoformat(),
        },
    }


def _read_umask() -> int:
    current = os.umask(0)
    os.umask(current)
    return current


# Read once at import (before any threads start): os.umask can only be read by setting it.
_UMASK = _read_umask()


def _file_mode() -> int:
    """What a normally created file gets under the umask (Unraid: UMASK, default 002)."""
    return 0o666 & ~_UMASK


def _write_json_atomic(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".tmp-", suffix=".json")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(data, handle, ensure_ascii=False, indent=1, default=str)
        os.chmod(tmp, _file_mode())  # mkstemp makes it 600; match the video and thumb files
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def write_metadata(
    media_root: Path, relative_path: str, info: dict[str, Any], tastebud: dict[str, Any]
) -> None:
    """Full yt-dlp info plus a small 'tastebud' block. Enough to rebuild the DB.

    automatic_captions is reduced to its language codes: on YouTube it is ~10 MB of
    signed caption URLs (one per translated language) that expire within hours.
    """
    data = {k: v for k, v in info.items() if not k.startswith("_tastebud")}
    if isinstance(data.get("automatic_captions"), dict):
        data["automatic_captions"] = sorted(data["automatic_captions"])
    data["tastebud"] = tastebud
    _write_json_atomic(media_root / relative_path, data)


def read_metadata(media_root: Path, relative_path: str) -> dict[str, Any] | None:
    path = media_root / relative_path
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def update_metadata_metrics(
    media_root: Path, relative_path: str, metrics: dict[str, int | None], fetched_at: datetime
) -> bool:
    """Record a metrics refresh in the metadata JSON. False if the file is missing."""
    data = read_metadata(media_root, relative_path)
    if data is None:
        return False
    for field, value in metrics.items():
        if value is not None:
            data[field] = value
    block = data.setdefault("tastebud", {})
    block.setdefault("metrics_refreshed_at", []).append(fetched_at.isoformat())
    _write_json_atomic(media_root / relative_path, data)
    return True
