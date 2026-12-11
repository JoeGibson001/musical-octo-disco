"""Settings for the importer, read from environment variables."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path


def _env(name: str, default: str = "") -> str:
    return os.environ.get(name, default).strip()


def read_version() -> str:
    """Find the repo's VERSION file (it sits above the app package)."""
    for parent in Path(__file__).resolve().parents:
        candidate = parent / "VERSION"
        if candidate.is_file():
            return candidate.read_text(encoding="utf-8").strip()
    return "0.0.0"


@dataclass(frozen=True)
class Settings:
    data_dir: Path = Path("/data")
    media_dir: Path = Path("/media")
    # Shared with tastebud; holds generated service tokens.
    secrets_dir: Path = Path("/secrets")
    database_url: str = ""
    # Token tastebud's admin menu uses to call this importer's API.
    api_token: str = field(default="", repr=False)
    # Where tastebud is, and the token for its /internal API.
    tastebud_url: str = "http://tastebud:8000"
    tastebud_token: str = field(default="", repr=False)
    timezone: str = "Australia/Sydney"
    # yt-dlp politeness: seconds between requests, and between downloads.
    sleep_requests: float = 1.0
    sleep_interval: float = 2.0
    max_sleep_interval: float = 5.0
    # How many videos a channel/playlist import takes when no limit is given, and
    # how many a new watch imports on its first check (INITIAL_IMPORT_LIMIT).
    default_import_limit: int = 30
    # How many new videos a later watch check looks for (WATCH_CHECK_LIMIT). A check
    # keeps listing further back until it finds that many it doesn't have, reaches the
    # end of the listing, or has looked WATCH_SCAN_MAX deep.
    watch_check_limit: int = 30
    watch_scan_max: int = 1000
    # Metrics are refreshed for videos published within this many days.
    metrics_refresh_days: int = 30
    # Recipes (services/recipes.py): seconds between page fetches, how many recipes a
    # recipe watch's first check imports (the whole catalogue), how many later checks
    # import, and how many young recipes a check re-reads for fresh ratings.
    recipe_sleep: float = 3.0
    recipe_initial_limit: int = 3000
    recipe_check_limit: int = 100
    recipe_refresh_per_check: int = 10
    # Date idea research (CLAUDE.md section 22): the Claude API key (ANTHROPIC_API_KEY,
    # set by Joe in .env) and model.
    anthropic_api_key: str = field(default="", repr=False)
    claude_model: str = "claude-opus-5-5"
    # Monthly cap on research spend (US$) when tastebud doesn't send one with a request.
    claude_monthly_cap: float = 5.0
    # Rate-limit cooldown per source; doubles on each repeat.
    cooldown_hours: float = 2.0
    # How often the scheduler looks for due checks.
    schedule_tick_seconds: float = 30.0
    # Outbound network (services/netguard.py). With a proxy, every request to a
    # source goes through it and direct connections to public addresses are refused.
    proxy_url: str = field(default="", repr=False)
    # DNS over HTTPS endpoints (https:// with an IP address). No plaintext DNS.
    doh_urls: tuple[str, ...] = ("https://1.1.1.1/dns-query", "https://8.8.8.8/resolve")
    # Install the network guard (tests turn it off).
    network_guard: bool = True
    # yt-dlp plugins from PyPI, installed when the container starts (EXTRA_PIP_PACKAGES).
    extra_pip_packages: str = ""
    # Load yt-dlp plugins from plugin_dir at start (tests load them by hand).
    load_plugins: bool = True
    # Run the background job worker and scheduler (tests turn these off).
    start_worker: bool = True
    start_scheduler: bool = True
    version: str = field(default_factory=read_version)

    def __post_init__(self) -> None:
        if not self.database_url:
            url = f"sqlite:///{(self.data_dir / 'importer.db').as_posix()}"
            object.__setattr__(self, "database_url", url)

    @property
    def plugin_dir(self) -> Path:
        return self.data_dir / "yt-dlp-plugins"

    @property
    def media_subdirs(self) -> tuple[Path, Path, Path]:
        return (self.media_dir / "videos", self.media_dir / "thumbs", self.media_dir / "metadata")

    @classmethod
    def from_env(cls) -> Settings:
        return cls(
            data_dir=Path(_env("DATA_DIR", "/data")),
            media_dir=Path(_env("MEDIA_DIR", "/media")),
            secrets_dir=Path(_env("SECRETS_DIR", "/secrets")),
            database_url=_env("DATABASE_URL"),
            api_token=_env("IMPORTER_API_TOKEN"),
            tastebud_url=_env("TASTEBUD_URL", "http://tastebud:8000"),
            tastebud_token=_env("IMPORTER_TOKEN"),
            timezone=_env("TZ", "Australia/Sydney"),
            sleep_requests=float(_env("SLEEP_REQUESTS", "1") or 1),
            sleep_interval=float(_env("SLEEP_INTERVAL", "2") or 2),
            max_sleep_interval=float(_env("MAX_SLEEP_INTERVAL", "5") or 5),
            default_import_limit=int(_env("INITIAL_IMPORT_LIMIT", "30") or 30),
            watch_check_limit=int(_env("WATCH_CHECK_LIMIT", "30") or 30),
            watch_scan_max=int(_env("WATCH_SCAN_MAX", "1000") or 1000),
            metrics_refresh_days=int(_env("METRICS_REFRESH_DAYS", "30") or 30),
            cooldown_hours=float(_env("RATE_LIMIT_COOLDOWN_HOURS", "2") or 2),
            recipe_sleep=float(_env("RECIPE_SLEEP", "3") or 3),
            recipe_initial_limit=int(_env("RECIPE_INITIAL_LIMIT", "3000") or 3000),
            recipe_check_limit=int(_env("RECIPE_CHECK_LIMIT", "100") or 100),
            proxy_url=_env("PROXY_URL"),
            anthropic_api_key=_env("ANTHROPIC_API_KEY"),
            claude_model=_env("CLAUDE_MODEL", "claude-opus-5-5") or "claude-opus-5-5",
            claude_monthly_cap=float(_env("CLAUDE_MONTHLY_CAP", "5") or 5),
            extra_pip_packages=_env("EXTRA_PIP_PACKAGES"),
            doh_urls=tuple(
                u.strip()
                for u in (
                    _env("DOH_URLS") or "https://1.1.1.1/dns-query,https://8.8.8.8/resolve"
                ).split(",")
                if u.strip()
            ),
        )

    @property
    def archive_file(self) -> Path:
        """yt-dlp style download archive ("<platform> <id>" per line)."""
        return self.data_dir / "download-archive.txt"

    @property
    def incoming_dir(self) -> Path:
        """Work area on the media volume, so finished files can be moved, not copied."""
        return self.media_dir / ".incoming"
