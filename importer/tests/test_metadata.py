from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

from app.services import metadata


def test_platform_of() -> None:
    assert metadata.platform_of({"extractor_key": "Youtube"}) == "youtube"
    assert metadata.platform_of({"ie_key": "TikTok"}) == "tiktok"
    assert metadata.platform_of({"extractor_key": "Some-Site"}) == "some_site"
    assert metadata.platform_of({}) == "unknown"


def test_media_paths_are_safe() -> None:
    paths = metadata.media_paths("youtube", "abc/../x y")
    assert paths.video == "videos/youtube/abc_.._x_y.mp4"
    assert ".." not in Path(paths.video).parts
    assert paths.thumb.endswith(".jpg")
    assert paths.metadata.startswith("metadata/youtube/")


def test_extract_tags() -> None:
    info = {
        "tags": ["Pasta", "pasta", " Comfort  Food "],
        "categories": ["Howto & Style"],
        "title": "Best carbonara #Pasta #quickDinner",
        "description": "Recipe below\n#italian #pasta and a link https://x.y/#anchor",
    }
    assert metadata.extract_tags(info) == [
        "pasta",
        "comfort food",
        "howto & style",
        "quickdinner",
        "italian",
    ]


def test_creator_from_info() -> None:
    info = {
        "uploader_id": "@andy_cooks",
        "channel": "Andy Cooks",
        "channel_id": "UCqNkn5PNeSqbQTAR5RP-L-Q",
        "channel_url": "https://www.youtube.com/channel/UCqNkn5PNeSqbQTAR5RP-L-Q",
        "channel_follower_count": 6390000,
    }
    assert metadata.creator_from_info(info) == {
        "name": "Andy Cooks",
        "handle": "andy_cooks",
        "external_id": "UCqNkn5PNeSqbQTAR5RP-L-Q",
        "url": "https://www.youtube.com/channel/UCqNkn5PNeSqbQTAR5RP-L-Q",
        "follower_count": 6390000,
    }
    assert metadata.creator_from_info({}) is None


def test_published_at() -> None:
    ts = metadata.published_at({"timestamp": 1796370080})
    assert ts == datetime.fromtimestamp(1796370080, UTC)
    assert metadata.published_at({"upload_date": "20261204"}) == datetime(2026, 12, 4, tzinfo=UTC)
    assert metadata.published_at({"upload_date": "bad"}) is None


def test_metrics() -> None:
    m = metadata.metrics_from_info({"view_count": "142636", "like_count": 5382})
    assert m == {
        "view_count": 142636,
        "like_count": 5382,
        "comment_count": None,
        "repost_count": None,
    }
    assert metadata.has_metrics(m)
    assert not metadata.has_metrics(metadata.metrics_from_info({}))


def test_metadata_json_roundtrip(tmp_path: Path) -> None:
    rel = "metadata/youtube/abc.json"
    info = {
        "id": "abc",
        "view_count": 10,
        "_tastebud_has_thumb": True,
        "automatic_captions": {"fr": [{"url": "x"}], "en": [{"url": "y"}]},
    }
    metadata.write_metadata(tmp_path, rel, info, {"job_id": 1})
    data = json.loads((tmp_path / rel).read_text())
    assert data["id"] == "abc"
    assert data["tastebud"] == {"job_id": 1}
    assert "_tastebud_has_thumb" not in data
    assert data["automatic_captions"] == ["en", "fr"]
    # Like any other new file under the process umask (022 in the test image: 644).
    assert (tmp_path / rel).stat().st_mode & 0o777 == 0o666 & ~metadata._UMASK

    when = datetime(2026, 12, 6, tzinfo=UTC)
    assert metadata.update_metadata_metrics(
        tmp_path, rel, {"view_count": 99, "like_count": None}, when
    )
    data = json.loads((tmp_path / rel).read_text())
    assert data["view_count"] == 99
    assert data["tastebud"]["metrics_refreshed_at"] == [when.isoformat()]
    assert not metadata.update_metadata_metrics(tmp_path, "missing.json", {}, when)


def test_metadata_follows_a_group_writable_umask(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(metadata, "_UMASK", 0o002)  # Unraid default (UMASK=002)
    metadata.write_metadata(tmp_path, "metadata/x/a.json", {"id": "a"}, {})
    assert (tmp_path / "metadata/x/a.json").stat().st_mode & 0o777 == 0o664
