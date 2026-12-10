"""yt-dlp wrapper: list a URL's videos, download one video."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

from app.config import Settings
from app.services import avatars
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
    # How many entries the site listed, before any without a link were dropped (so a
    # caller can tell a full page from the end of the listing). None: len(entries).
    listed: int | None = None


@dataclass
class DownloadedVideo:
    info: dict[str, Any]
    platform: str
    external_id: str
    video_file: Path
    thumb_file: Path | None


# Says whether a video (platform, id) is already imported, so it isn't downloaded again.
KnownFn = Callable[[str, str], bool]


class Downloader(Protocol):
    def list(self, url: str, limit: int) -> Listing: ...

    def download(
        self, url: str, workdir: Path, known: KnownFn | None = None
    ) -> DownloadedVideo | None:
        """Download one video. None if `known` says we already have it (checked once
        the video's id is known, before anything is downloaded)."""
        ...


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


def _entry_target(entry: dict[str, Any]) -> tuple[str | None, str | None]:
    """The link to download a listed video from, and its extractor key.

    Most listings give link entries ("url" is the video's page, "ie_key" its
    extractor). Some (e.g. API-based search extractors) give full video entries
    instead: there "url" is the raw media file, which yt-dlp would download with
    the Generic extractor and no metadata, so use the video's page and the
    extractor that made the entry.
    """
    if entry.get("_type") in ("url", "url_transparent"):
        return entry.get("url") or entry.get("webpage_url"), entry.get("ie_key")
    return (
        entry.get("webpage_url") or entry.get("url"),
        entry.get("extractor_key") or entry.get("ie_key"),
    )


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
                entry_url, key = _entry_target(e)
                if not entry_url:
                    continue
                entries.append(
                    ListedEntry(
                        url=entry_url,
                        platform=platform_of({"ie_key": key}) if key else None,
                        external_id=e.get("id"),
                        title=e.get("title") or "",
                        metrics=metrics_from_info(e),
                    )
                )
            return Listing(
                is_single=False, entries=entries, title=info.get("title"), listed=len(raw)
            )
        single = ListedEntry(
            url=info.get("webpage_url") or url,
            platform=platform_of(info),
            external_id=info.get("id"),
            title=info.get("title") or "",
            metrics=metrics_from_info(info),
        )
        return Listing(is_single=True, entries=[single], title=info.get("title"))

    def download(
        self, url: str, workdir: Path, known: KnownFn | None = None
    ) -> DownloadedVideo | None:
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
                # Look the video up first: a listing entry may not have said its id, and
                # a video we already have shouldn't be downloaded just to find that out.
                info = ydl.extract_info(url, download=False)
                if (
                    info
                    and known is not None
                    and info.get("id") is not None
                    and known(platform_of(info), str(info["id"]))
                ):
                    return None
                if info:
                    info = ydl.process_ie_result(info, download=True)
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

    def fetch_avatar(self, info: dict[str, Any], dest: Path) -> bool:
        """Save the creator's profile picture (any image format) at dest. False if none.

        Goes through the same yt-dlp settings (proxy) as everything else.
        """
        import yt_dlp
        from yt_dlp.networking.exceptions import RequestError

        url = avatars.url_from_info(info)
        channel = None if url else avatars.channel_page(info)
        if not url and not channel:
            return False
        try:
            with yt_dlp.YoutubeDL(self._base_opts()) as ydl:
                if channel:
                    # process=False: just the channel page, not its video list.
                    page = ydl.extract_info(channel, download=False, process=False) or {}
                    url = avatars.url_from_channel(page)
                    if not url:
                        return False
                with ydl.urlopen(url) as response:
                    data = response.read(avatars.MAX_BYTES + 1)
        except yt_dlp.utils.DownloadError as exc:
            raise DownloadError(str(exc)) from exc
        except RequestError as exc:
            raise DownloadError(f"Could not fetch the profile picture: {exc}") from exc
        if not data:
            return False
        if len(data) > avatars.MAX_BYTES:
            raise DownloadError("The profile picture is too big.")
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(data)
        return True
