"""Live tests against the real test feed. Run with: pytest -m live"""

from __future__ import annotations

import pytest

from app.config import Settings
from app.services.downloader import YtDlpDownloader
from app.services.transcode import finalise_mp4

TEST_FEED = "https://www.youtube.com/@andy_cooks/shorts"

pytestmark = pytest.mark.live


def test_list_and_download_one(settings: Settings) -> None:
    lines: list[str] = []
    downloader = YtDlpDownloader(settings, lines.append)
    listing = downloader.list(TEST_FEED, 3)
    assert not listing.is_single
    assert 1 <= len(listing.entries) <= 3
    entry = listing.entries[0]
    assert entry.platform == "youtube"
    assert entry.external_id

    workdir = settings.media_dir / ".incoming" / "live"
    video = downloader.download(entry.url, workdir)
    assert video.platform == "youtube"
    assert video.info["uploader_id"] == "@andy_cooks"
    assert video.thumb_file is not None
    result = finalise_mp4(video.video_file, workdir / "final.mp4")
    assert (result.vcodec, result.acodec) == ("h264", "aac")
    assert min(result.width or 0, result.height or 0) <= 1080
    assert not [line for line in lines if "JavaScript runtime" in line]
