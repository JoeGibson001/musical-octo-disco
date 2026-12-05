"""Secrets that are generated on first start, so nobody has to type them in.

The two service tokens live in a folder shared by both containers (/secrets).
Whichever service starts first creates a token; the other reads it.
Values set in the environment always win.
"""

from __future__ import annotations

import os
import secrets
import time
from dataclasses import replace
from pathlib import Path

from app.config import Settings

IMPORTER_TOKEN_FILE = "importer_token"
IMPORTER_API_TOKEN_FILE = "importer_api_token"


def load_or_create_secret(path: Path, nbytes: int = 32) -> str:
    """Read a secret from `path`, creating it (mode 600) with a random value if missing."""
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        # Another process may be writing it right now.
        for _ in range(50):
            value = path.read_text(encoding="utf-8").strip()
            if value:
                return value
            time.sleep(0.1)
        raise RuntimeError(f"Secret file {path} is empty") from None
    value = secrets.token_hex(nbytes)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write(value + "\n")
    return value


def with_generated_secrets(settings: Settings) -> Settings:
    changes: dict[str, str] = {}
    if not settings.importer_token:
        path = settings.secrets_dir / IMPORTER_TOKEN_FILE
        changes["importer_token"] = load_or_create_secret(path)
    if not settings.importer_api_token:
        path = settings.secrets_dir / IMPORTER_API_TOKEN_FILE
        changes["importer_api_token"] = load_or_create_secret(path)
    return replace(settings, **changes) if changes else settings
