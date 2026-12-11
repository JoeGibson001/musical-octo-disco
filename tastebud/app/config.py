"""Settings for the tastebud web app, read from environment variables."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path


def _env(name: str, default: str = "") -> str:
    return os.environ.get(name, default).strip()


def _env_int(name: str, default: int) -> int:
    raw = _env(name)
    return int(raw) if raw else default


def _env_float(name: str, default: float) -> float:
    raw = _env(name)
    return float(raw) if raw else default


def _env_bool(name: str, default: bool) -> bool:
    raw = _env(name).lower()
    if not raw:
        return default
    return raw in {"1", "true", "yes", "on"}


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
    # Shared with the importer; holds generated service tokens.
    secrets_dir: Path = Path("/secrets")
    database_url: str = ""
    admin_username: str = ""
    admin_password: str = field(default="", repr=False)
    # Token the importer uses to call our /internal API.
    importer_token: str = field(default="", repr=False)
    # Token we use to call the importer's API.
    importer_api_token: str = field(default="", repr=False)
    importer_url: str = "http://tastebud-importer:8000"
    # Movies and TV (CLAUDE.md section 22): a Jellyfin server, set in .env for now.
    jellyfin_url: str = ""
    jellyfin_api_key: str = field(default="", repr=False)
    jellyfin_link_url: str = ""
    cookie_secure: bool = True
    session_days: int = 365
    login_max_failures: int = 5
    login_window_minutes: int = 15
    min_password_length: int = 12
    timezone: str = "Australia/Sydney"
    # A video counts as watched after a verdict or this many seconds of play.
    watched_seconds: float = 3.0
    # Feed rank = (1 - w) * popularity + w * preference.
    preference_weight: float = 0.2
    # "Fetch more" on a creator or tag imports this many of its most recent videos.
    request_import_limit: int = 30
    # Recompute popularity as soon as the app starts (then hourly). Tests turn it off.
    refresh_on_start: bool = True
    version: str = field(default_factory=read_version)

    def __post_init__(self) -> None:
        if not self.database_url:
            url = f"sqlite:///{(self.data_dir / 'tastebud.db').as_posix()}"
            object.__setattr__(self, "database_url", url)

    @classmethod
    def from_env(cls) -> Settings:
        return cls(
            data_dir=Path(_env("DATA_DIR", "/data")),
            media_dir=Path(_env("MEDIA_DIR", "/media")),
            secrets_dir=Path(_env("SECRETS_DIR", "/secrets")),
            database_url=_env("DATABASE_URL"),
            admin_username=_env("ADMIN_USERNAME", "admin"),
            admin_password=os.environ.get("ADMIN_PASSWORD", ""),
            importer_token=_env("IMPORTER_TOKEN"),
            importer_api_token=_env("IMPORTER_API_TOKEN"),
            importer_url=_env("IMPORTER_URL", "http://tastebud-importer:8000"),
            jellyfin_url=_env("JELLYFIN_URL"),
            jellyfin_api_key=_env("JELLYFIN_API_KEY"),
            jellyfin_link_url=_env("JELLYFIN_LINK_URL"),
            cookie_secure=_env_bool("COOKIE_SECURE", True),
            session_days=_env_int("SESSION_DAYS", 365),
            login_max_failures=_env_int("LOGIN_MAX_FAILURES", 5),
            login_window_minutes=_env_int("LOGIN_WINDOW_MINUTES", 15),
            min_password_length=_env_int("MIN_PASSWORD_LENGTH", 12),
            timezone=_env("TZ", "Australia/Sydney"),
            watched_seconds=_env_float("WATCHED_SECONDS", 3.0),
            preference_weight=min(max(_env_float("PREFERENCE_WEIGHT", 0.2), 0.0), 1.0),
            request_import_limit=min(max(_env_int("REQUEST_IMPORT_LIMIT", 30), 1), 500),
        )
