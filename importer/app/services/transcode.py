"""Make every video an H.264 + AAC MP4 with faststart, using ffprobe and ffmpeg."""

from __future__ import annotations

import json
import os
import subprocess
from dataclasses import dataclass
from pathlib import Path

MAX_SHORT_SIDE = 1080


class TranscodeError(RuntimeError):
    pass


@dataclass(frozen=True)
class ProbeResult:
    vcodec: str | None
    acodec: str | None
    width: int | None
    height: int | None
    duration: float | None


def probe(path: Path) -> ProbeResult:
    cmd = [
        "ffprobe",
        "-v",
        "error",
        "-show_entries",
        "stream=codec_type,codec_name,width,height:format=duration",
        "-of",
        "json",
        str(path),
    ]
    result = subprocess.run(cmd, capture_output=True, text=True, timeout=120, check=False)
    if result.returncode != 0:
        raise TranscodeError(f"ffprobe failed: {result.stderr.strip()[:500]}")
    data = json.loads(result.stdout or "{}")
    video = next((s for s in data.get("streams", []) if s.get("codec_type") == "video"), {})
    audio = next((s for s in data.get("streams", []) if s.get("codec_type") == "audio"), {})
    duration = data.get("format", {}).get("duration")
    return ProbeResult(
        vcodec=video.get("codec_name"),
        acodec=audio.get("codec_name"),
        width=video.get("width"),
        height=video.get("height"),
        duration=float(duration) if duration else None,
    )


def needs_transcode(info: ProbeResult) -> bool:
    too_big = min(info.width or 0, info.height or 0) > MAX_SHORT_SIDE
    return info.vcodec != "h264" or info.acodec not in ("aac", None) or too_big


def finalise_mp4(src: Path, dst: Path) -> ProbeResult:
    """Write `dst` as a browser-friendly MP4. Remux if possible, transcode if not."""
    info = probe(src)
    if info.vcodec is None:
        raise TranscodeError("The download has no video stream.")
    dst.parent.mkdir(parents=True, exist_ok=True)
    if needs_transcode(info):
        # Keep the shorter side at most 1080 px, whichever way round the video is.
        scale = (
            f"scale='if(lte(iw,ih),min({MAX_SHORT_SIDE},iw),-2)'"
            f":'if(lte(iw,ih),-2,min({MAX_SHORT_SIDE},ih))'"
        )
        codec_args = [
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "23", "-pix_fmt", "yuv420p",
            "-vf", scale, "-c:a", "aac", "-b:a", "128k",
        ]  # fmt: skip
    else:
        codec_args = ["-c", "copy"]
    cmd = [
        "ffmpeg", "-y", "-v", "error", "-i", str(src),
        "-map", "0:v:0", "-map", "0:a:0?", *codec_args,
        "-movflags", "+faststart", "-f", "mp4", str(dst),
    ]  # fmt: skip
    result = subprocess.run(cmd, capture_output=True, text=True, timeout=3600, check=False)
    if result.returncode != 0:
        dst.unlink(missing_ok=True)
        raise TranscodeError(f"ffmpeg failed: {result.stderr.strip()[:500]}")
    return probe(dst)


THUMB_WIDTH = 720

# Reposts: a difference hash of three frames (a quarter, half and three quarters of the
# way through), so tastebud can tell when the same clip was uploaded again.
FINGERPRINT_AT = (0.25, 0.5, 0.75)
_HASH_W, _HASH_H = 9, 8


def dhash(pixels: bytes) -> int:
    """64-bit difference hash of a 9x8 greyscale image (one byte a pixel, row by row):
    each bit says whether a pixel is brighter than the one to its right."""
    if len(pixels) != _HASH_W * _HASH_H:
        raise TranscodeError("The frame for the fingerprint is the wrong size.")
    value = 0
    for row in range(_HASH_H):
        line = pixels[row * _HASH_W : (row + 1) * _HASH_W]
        for col in range(_HASH_W - 1):
            value = (value << 1) | (1 if line[col] > line[col + 1] else 0)
    return value


def fingerprint(src: Path) -> str:
    """Three frames' difference hashes as 48 hex digits. ffmpeg only reads the local
    file. Raises TranscodeError if a frame can't be taken."""
    duration = probe(src).duration
    if not duration or duration <= 0:
        raise TranscodeError("The video has no length, so no fingerprint.")
    parts = []
    for share in FINGERPRINT_AT:
        cmd = [
            "ffmpeg", "-nostdin", "-v", "error", "-ss", f"{duration * share:.3f}", "-i", str(src),
            "-frames:v", "1", "-vf", f"format=gray,scale={_HASH_W}:{_HASH_H}:flags=area",
            "-f", "rawvideo", "-pix_fmt", "gray", "pipe:1",
        ]  # fmt: skip
        result = subprocess.run(cmd, capture_output=True, timeout=120, check=False)
        if result.returncode != 0:
            err = result.stderr.decode(errors="replace").strip()[:300]
            raise TranscodeError(f"ffmpeg could not take a frame: {err}")
        parts.append(f"{dhash(result.stdout):016x}")
    return "".join(parts)


def frame_thumbnail(src: Path, dst: Path) -> None:
    """Save one frame of a local video as a JPEG, for sites that give no thumbnail.

    The frame is a second in (or the middle of a shorter clip), at most THUMB_WIDTH
    wide. ffmpeg only reads the local file.
    """
    try:
        duration = probe(src).duration
    except TranscodeError:
        duration = None
    at = 1.0 if duration is None or duration >= 2 else max(duration / 2, 0.0)
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_name(f"{dst.stem}.part.jpg")
    cmd = [
        "ffmpeg", "-nostdin", "-y", "-v", "error", "-ss", f"{at:.2f}", "-i", str(src),
        "-frames:v", "1", "-vf", f"scale='min({THUMB_WIDTH},iw)':-2", "-q:v", "3", str(tmp),
    ]  # fmt: skip
    result = subprocess.run(cmd, capture_output=True, text=True, timeout=120, check=False)
    if result.returncode != 0 or not tmp.is_file() or tmp.stat().st_size == 0:
        tmp.unlink(missing_ok=True)
        raise TranscodeError(f"ffmpeg could not take a frame: {result.stderr.strip()[:300]}")
    os.replace(tmp, dst)
