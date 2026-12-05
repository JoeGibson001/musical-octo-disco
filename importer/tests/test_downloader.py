"""Listing entries and profile picture helpers (no network)."""

from __future__ import annotations

from pathlib import Path
from typing import Any, ClassVar

import pytest

from app.services import avatars
from app.services.downloader import YtDlpDownloader, _entry_target
from app.services.transcode import probe

# A full video entry, as API-based search extractors list them (trimmed from a real one).
FULL_ENTRY = {
    "id": "regulartepidwrasse",
    "url": "https://media.example.invalid/RegularTepidWrasse.mp4",
    "webpage_url": "https://example.invalid/watch/regulartepidwrasse",
    "extractor_key": "RedGifs",
    "title": "Some tags",
    "view_count": 7072943,
    "like_count": 7184,
}
LINK_ENTRY = {
    "_type": "url",
    "ie_key": "Youtube",
    "id": "o2zKEHAgh28",
    "url": "https://www.youtube.com/shorts/o2zKEHAgh28",
    "view_count": 10,
}


def test_link_entries_use_their_url_and_ie_key() -> None:
    assert _entry_target(LINK_ENTRY) == ("https://www.youtube.com/shorts/o2zKEHAgh28", "Youtube")


def test_full_entries_use_the_video_page_not_the_media_file() -> None:
    assert _entry_target(FULL_ENTRY) == (
        "https://example.invalid/watch/regulartepidwrasse",
        "RedGifs",
    )
    assert _entry_target({"url": "https://x.invalid/v/1"}) == ("https://x.invalid/v/1", None)


class FakeYDL:
    result: ClassVar[dict[str, Any]] = {}

    def __init__(self, opts: dict[str, Any]) -> None:
        self.opts = opts

    def __enter__(self) -> FakeYDL:
        return self

    def __exit__(self, *exc: object) -> None:
        pass

    def extract_info(self, url: str, download: bool = False) -> dict[str, Any]:
        return self.result


def test_listing_full_entries(settings, monkeypatch: pytest.MonkeyPatch) -> None:
    import yt_dlp

    FakeYDL.result = {"_type": "playlist", "entries": [FULL_ENTRY, LINK_ENTRY]}
    monkeypatch.setattr(yt_dlp, "YoutubeDL", FakeYDL)
    listing = YtDlpDownloader(settings, lambda line: None).list("https://x.invalid/explore", 5)
    full, link = listing.entries
    assert (full.url, full.platform, full.external_id) == (
        "https://example.invalid/watch/regulartepidwrasse",
        "redgifs",
        "regulartepidwrasse",
    )
    assert full.metrics["view_count"] == 7072943
    assert (link.platform, link.external_id) == ("youtube", "o2zKEHAgh28")


# --- profile pictures -------------------------------------------------------------------


def test_avatar_paths() -> None:
    creator = {"name": "Andy Cooks", "handle": "andy_cooks", "external_id": "UCxyz"}
    assert avatars.relative_path("youtube", creator) == "avatars/youtube/UCxyz.jpg"
    assert avatars.relative_path("x", {"name": "Mia", "handle": "mia"}) == "avatars/x/mia.jpg"
    assert avatars.relative_path("x", {"name": "a/b"}) == "avatars/x/a_b.jpg"
    assert avatars.relative_path("x", {"name": ""}) is None


def test_avatar_links() -> None:
    assert avatars.url_from_info({"uploader_avatar": "https://p.invalid/a.png"}) == (
        "https://p.invalid/a.png"
    )
    assert avatars.url_from_info({"channel_avatar": "https://p.invalid/b.png"}) == (
        "https://p.invalid/b.png"
    )
    assert avatars.url_from_info({"uploader_avatar": "file:///etc/passwd"}) is None
    yt = {"extractor_key": "Youtube", "channel_url": "https://www.youtube.com/channel/UCxyz"}
    assert avatars.channel_page(yt) == "https://www.youtube.com/channel/UCxyz"
    other = {"extractor_key": "Generic", "channel_url": "https://x.invalid/c"}
    assert avatars.channel_page(other) is None
    channel = {
        "thumbnails": [
            {"id": "banner_uncropped", "url": "https://p.invalid/banner"},
            {"url": "https://p.invalid/plain"},
            {"id": "avatar_uncropped", "url": "https://p.invalid/avatar"},
        ]
    }
    assert avatars.url_from_channel(channel) == "https://p.invalid/avatar"
    assert avatars.url_from_channel({"thumbnails": [{"url": "https://p.invalid/x"}]}) is None


def test_avatar_converted_to_a_small_jpeg(png_image: Path, tmp_path: Path) -> None:
    out = tmp_path / "a.jpg"
    avatars.to_jpeg(png_image, out)
    assert out.read_bytes()[:2] == b"\xff\xd8"
    result = probe(out)
    assert (result.width, result.height) == (512, 341)


def test_bad_image_raises(tmp_path: Path) -> None:
    junk = tmp_path / "junk.img"
    junk.write_bytes(b"<html>not a picture</html>")
    with pytest.raises(avatars.AvatarError):
        avatars.to_jpeg(junk, tmp_path / "out.jpg")


def test_fetch_avatar_without_a_source_does_nothing(settings, tmp_path: Path) -> None:
    fetch = YtDlpDownloader(settings, lambda line: None).fetch_avatar
    assert fetch({"extractor_key": "Generic", "uploader": "x"}, tmp_path / "a.img") is False
    assert not (tmp_path / "a.img").exists()
