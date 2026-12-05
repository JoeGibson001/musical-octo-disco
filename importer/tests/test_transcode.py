from __future__ import annotations

from pathlib import Path

import pytest

from app.services.transcode import TranscodeError, finalise_mp4, probe


def _moov_before_mdat(path: Path) -> bool:
    data = path.read_bytes()
    return 0 <= data.find(b"moov") < data.find(b"mdat")


def test_h264_is_remuxed_with_faststart(h264_clip: Path, tmp_path: Path) -> None:
    out = tmp_path / "out.mp4"
    result = finalise_mp4(h264_clip, out)
    assert (result.vcodec, result.acodec) == ("h264", "aac")
    assert (result.width, result.height) == (108, 192)
    assert _moov_before_mdat(out)


def test_vp9_is_transcoded(vp9_clip: Path, tmp_path: Path) -> None:
    assert probe(vp9_clip).vcodec == "vp9"
    out = tmp_path / "out.mp4"
    result = finalise_mp4(vp9_clip, out)
    assert (result.vcodec, result.acodec) == ("h264", "aac")
    assert _moov_before_mdat(out)


def test_not_a_video(tmp_path: Path) -> None:
    bad = tmp_path / "bad.mp4"
    bad.write_bytes(b"not a video")
    with pytest.raises(TranscodeError):
        finalise_mp4(bad, tmp_path / "out.mp4")
