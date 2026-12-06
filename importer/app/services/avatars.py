"""Creator profile pictures, saved as /media/avatars/<platform>/<creator>.jpg.

Where the picture comes from:
- `uploader_avatar` (or `channel_avatar`) in the video's info: a link set by the
  extractor, e.g. a yt-dlp plugin. yt-dlp has no standard field for it.
- YouTube: the channel page's "avatar_uncropped" image (one extra request per
  creator, only while the creator has no picture yet).

Each creator's picture is fetched once. It is converted to a JPEG of at most
AVATAR_SIZE pixels a side with ffmpeg, which only ever reads the local file.
"""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

from app.services.metadata import platform_of, safe_id

AVATAR_FIELDS = ("uploader_avatar", "channel_avatar")
CHANNEL_PAGE_PLATFORMS = frozenset({"youtube"})
AVATAR_SIZE = 512
MAX_BYTES = 5 * 1024 * 1024


class AvatarError(RuntimeError):
    pass


def creator_key(creator: dict[str, Any]) -> str | None:
    key = creator.get("external_id") or creator.get("handle") or creator.get("name")
    return str(key) if key else None


def relative_path(platform: str, creator: dict[str, Any]) -> str | None:
    """Where this creator's picture lives, relative to the media root."""
    key = creator_key(creator)
    return f"avatars/{platform}/{safe_id(key)}.jpg" if key else None


def _is_link(value: Any) -> bool:
    return isinstance(value, str) and value.startswith(("https://", "http://"))


def url_from_info(info: dict[str, Any]) -> str | None:
    for field in AVATAR_FIELDS:
        if _is_link(info.get(field)):
            return info[field]
    return None


def channel_page(info: dict[str, Any]) -> str | None:
    """The channel page to read the picture from, for platforms that have one there."""
    if platform_of(info) not in CHANNEL_PAGE_PLATFORMS:
        return None
    url = info.get("channel_url") or info.get("uploader_url")
    return url if _is_link(url) else None


def url_from_channel(channel: dict[str, Any]) -> str | None:
    """The avatar among a channel's thumbnails (YouTube: id "avatar_uncropped")."""
    thumbs = [t for t in channel.get("thumbnails") or [] if _is_link(t.get("url"))]
    for want in ("avatar_uncropped", "avatar"):
        for thumb in thumbs:
            if str(thumb.get("id") or "").startswith(want):
                return thumb["url"]
    return None


def to_jpeg(src: Path, dst: Path, max_side: int = AVATAR_SIZE) -> None:
    """Convert any image to a JPEG, shrinking it to max_side on the long side."""
    size = f"'min({max_side},iw)':'min({max_side},ih)'"
    scale = f"scale={size}:force_original_aspect_ratio=decrease"
    cmd = ["ffmpeg", "-nostdin", "-v", "error", "-y", "-i", str(src)]
    cmd += ["-vf", scale, "-frames:v", "1", "-q:v", "3", "-f", "image2", str(dst)]
    result = subprocess.run(cmd, capture_output=True, text=True, timeout=60, check=False)
    if result.returncode != 0 or not dst.exists():
        raise AvatarError(f"ffmpeg could not convert the picture: {result.stderr.strip()[:300]}")
