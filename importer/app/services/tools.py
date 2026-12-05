"""Versions of the external tools the importer depends on."""

from __future__ import annotations

import shutil
import subprocess


def ytdlp_version() -> str | None:
    try:
        from yt_dlp.version import __version__
    except ImportError:
        return None
    return __version__


def ffmpeg_version() -> str | None:
    path = shutil.which("ffmpeg")
    if path is None:
        return None
    try:
        result = subprocess.run(
            [path, "-version"], capture_output=True, text=True, timeout=10, check=False
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    first_line = result.stdout.splitlines()[0] if result.stdout else ""
    # "ffmpeg version 7.1.1-1 Copyright ..." -> "7.1.1-1"
    parts = first_line.split()
    return parts[2] if len(parts) > 2 and parts[1] == "version" else (first_line or None)
