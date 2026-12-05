"""yt-dlp wrapper: list a URL's videos, download one video."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

from app.config import Settings
from app.services.metadata import metrics_from_info, platform_of

LogFn = Callable[[str], None]

RATE_LIMIT_MARKERS = (
    "http error 429",
    "too many requests",
    "rate-limit",
    "rate limit",
    "confirm you're not a bot",
    "confirm you’re not a bot",  # noqa: RUF001 (curly apostrophe variant)
)
OUTDATED_MARKERS = ("please report this issue", "unable to extract", "nsig extraction failed")


class DownloadError(RuntimeError):
    def __init__(self, message: str) -> None:
        super().__init__(message)
        lowered = message.lower()
        self.rate_limited = any(m in lowered for m in RATE_LIMIT_MARKERS)
        self.maybe_outdated = any(m in lowered for m in OUTDATED_MARKERS)


@dataclass
class ListedEntry:
    url: str
    platform: str | None
    external_id: str | None
    title: str = ""
    metrics: dict[str, int | None] = field(default_factory=dict)


@dataclass
class Listing:
    is_single: bool
    entries: list[ListedEntry]
    title: str | None = None


@dataclass
class DownloadedVideo:
    info: dict[str, Any]
    platform: str
    external_id: str
    video_file: Path
    thumb_file: Path | None


class Downloader(Protocol):
    def list(self, url: str, limit: int) -> Listing: ...

    def download(self, url: str, workdir: Path) -> DownloadedVideo: ...


class _YtdlpLogger:
    """Sends yt-dlp warnings and errors to the job log; drops progress chatter."""

    def __init__(self, log: LogFn) -> None:
        self._log = log

    def debug(self, msg: str) -> None:
        pass

    def info(self, msg: str) -> None:
        pass

    def warning(self, msg: str) -> None:
        self._log(f"yt-dlp warning: {msg}")

    def error(self, msg: str) -> None:
        self._log(f"yt-dlp error: {msg}")


def _flatten(entries: Any, out: list[dict[str, Any]], limit: int) -> None:
    for entry in entries or []:
        if len(out) >= limit:
            return
        if not entry:
            continue
        if entry.get("entries"):
            _flatten(entry["entries"], out, limit)
        else:
            out.append(entry)


class YtDlpDownloader:
    def __init__(self, settings: Settings, log: LogFn) -> None:
        self.settings = settings
        self.log = log

    def _base_opts(self) -> dict[str, Any]:
        opts: dict[str, Any] = {
            "quiet": True,
            "no_warnings": False,
            "noprogress": True,
            "logger": _YtdlpLogger(self.log),
            "cachedir": str(self.settings.data_dir / "cache" / "yt-dlp"),
            "sleep_interval_requests": self.settings.sleep_requests,
            "retries": 3,
            "socket_timeout": 30,
            # Always yt-dlp's own downloader, so ffmpeg never fetches from the network
            # itself (it would bypass the network guard). ffmpeg only remuxes local files.
            "external_downloader": {"default": "native"},
        }
        # Always set, so yt-dlp never picks up HTTPS_PROXY from the environment on its own:
        # "" means direct (no proxy configured, or a source set to skip it).
        opts["proxy"] = self.settings.proxy_url
        return opts

    def list(self, url: str, limit: int) -> Listing:
        import yt_dlp

        opts = {**self._base_opts(), "extract_flat": "in_playlist", "playlistend": limit}
        try:
            with yt_dlp.YoutubeDL(opts) as ydl:
                info = ydl.extract_info(url, download=False)
        except yt_dlp.utils.DownloadError as exc:
            raise DownloadError(str(exc)) from exc
        if not info:
            raise DownloadError(f"Nothing found at {url}")
        if info.get("_type") in ("playlist", "multi_video") or "entries" in info:
            raw: list[dict[str, Any]] = []
            _flatten(info.get("entries"), raw, limit)
            entries = []
            for e in raw:
                entry_url = e.get("url") or e.get("webpage_url")
                if not entry_url:
                    continue
                key = e.get("ie_key")
                entries.append(
                    ListedEntry(
                        url=entry_url,
                        platform=platform_of({"ie_key": key}) if key else None,
                        external_id=e.get("id"),
                        title=e.get("title") or "",
                        metrics=metrics_from_info(e),
                    )
                )
            return Listing(is_single=False, entries=entries, title=info.get("title"))
        single = ListedEntry(
            url=info.get("webpage_url") or url,
            platform=platform_of(info),
            external_id=info.get("id"),
            title=info.get("title") or "",
            metrics=metrics_from_info(info),
        )
        return Listing(is_single=True, entries=[single], title=info.get("title"))

    def download(self, url: str, workdir: Path) -> DownloadedVideo:
        import yt_dlp

        workdir.mkdir(parents=True, exist_ok=True)
        opts = {
            **self._base_opts(),
            # Prefer H.264 + AAC, shorter side up to 1080 (works for vertical videos).
            "format": "bv*+ba/b",
            "format_sort": ["vcodec:h264", "res:1080", "acodec:aac"],
            "merge_output_format": "mp4",
            "outtmpl": str(workdir / "%(id)s.%(ext)s"),
            "noplaylist": True,
            "writethumbnail": True,
            "postprocessors": [{"key": "FFmpegThumbnailsConvertor", "format": "jpg"}],
            "sleep_interval": self.settings.sleep_interval,
            "max_sleep_interval": max(
                self.settings.max_sleep_interval, self.settings.sleep_interval
            ),
        }
        try:
            with yt_dlp.YoutubeDL(opts) as ydl:
                info = ydl.extract_info(url, download=True)
                info = ydl.sanitize_info(info)
        except yt_dlp.utils.DownloadError as exc:
            raise DownloadError(str(exc)) from exc
        if not info:
            raise DownloadError(f"Nothing downloaded from {url}")

        external_id = str(info.get("id"))
        video_file = None
        for item in info.get("requested_downloads") or []:
            path = item.get("filepath") or item.get("filename")
            if path and Path(path).exists():
                video_file = Path(path)
        if video_file is None:
            candidates = [p for p in workdir.glob(f"{external_id}.*") if p.suffix != ".jpg"]
            video_file = candidates[0] if candidates else None
        if video_file is None:
            raise DownloadError(f"yt-dlp finished but no video file was found for {url}")
        thumb = workdir / f"{external_id}.jpg"
        return DownloadedVideo(
            info=info,
            platform=platform_of(info),
            external_id=external_id,
            video_file=video_file,
            thumb_file=thumb if thumb.exists() else None,
        )
