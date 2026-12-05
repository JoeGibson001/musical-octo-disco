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
        )
