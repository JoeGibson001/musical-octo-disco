"""Tastebud importer: downloads videos with yt-dlp and registers them with tastebud."""

import os

# yt-dlp's lazy extractors match links with the built-in extractors' URL patterns, so a
# plugin that overrides an extractor to handle new kinds of link would never be asked.
# Must be set before yt_dlp.extractor is first used (the Dockerfile sets it too).
os.environ.setdefault("YTDLP_NO_LAZY_EXTRACTORS", "1")
