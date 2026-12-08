"""Storage use for the admin page: how much space Tastebud's media and data take, and
how much room is left on the disks they're on."""

from __future__ import annotations

import os
import shutil
from dataclasses import dataclass
from pathlib import Path

# The media volume's folders (CLAUDE.md section 9), in the order they're shown.
MEDIA_FOLDERS = (
    ("videos", "Videos"),
    ("thumbs", "Thumbnails"),
    ("metadata", "Metadata"),
    ("avatars", "Profile pictures"),
)


@dataclass(frozen=True)
class Usage:
    key: str
    label: str
    bytes: int
    files: int


@dataclass(frozen=True)
class Disk:
    key: str  # "media" or "data"
    label: str
    total: int
    used: int
    free: int


@dataclass(frozen=True)
class Storage:
    media: list[Usage]  # one per media folder, plus "other" when there is any
    data: list[Usage]  # the database (with its write-ahead log) and backups
    disks: list[Disk]  # the disk the media is on, and the data disk when it's another


def folder_usage(path: Path) -> tuple[int, int]:
    """Total size in bytes and number of files under path (0, 0 if it isn't there).
    Links aren't followed."""
    total = files = 0
    stack = [path]
    while stack:
        try:
            entries = os.scandir(stack.pop())
        except OSError:
            continue
        with entries:
            for entry in entries:
                try:
                    if entry.is_dir(follow_symlinks=False):
                        stack.append(Path(entry.path))
                    elif entry.is_file(follow_symlinks=False):
                        total += entry.stat(follow_symlinks=False).st_size
                        files += 1
                except OSError:
                    continue
    return total, files


def _disk(key: str, label: str, path: Path) -> Disk | None:
    try:
        usage = shutil.disk_usage(path)
    except OSError:
        return None
    return Disk(key, label, usage.total, usage.used, usage.free)


def _device(path: Path) -> int | None:
    try:
        return path.stat().st_dev
    except OSError:
        return None


def storage(media_dir: Path, data_dir: Path, database_path: Path | None) -> Storage:
    media: list[Usage] = []
    for key, label in MEDIA_FOLDERS:
        size, count = folder_usage(media_dir / key)
        media.append(Usage(key, label, size, count))
    all_size, all_count = folder_usage(media_dir)
    other_size = all_size - sum(u.bytes for u in media)
    other_count = all_count - sum(u.files for u in media)
    if other_count > 0:
        media.append(Usage("other", "Other", other_size, other_count))

    data: list[Usage] = []
    if database_path is not None:
        size = count = 0
        for suffix in ("", "-wal", "-shm"):
            part = database_path.with_name(database_path.name + suffix)
            if part.is_file():
                size += part.stat().st_size
                count += 1
        data.append(Usage("database", "Database", size, count))
    size, count = folder_usage(data_dir / "backups")
    data.append(Usage("backups", "Backups", size, count))

    disks = [d for d in [_disk("media", "Media disk", media_dir)] if d is not None]
    if _device(data_dir) != _device(media_dir):
        disk = _disk("data", "App data disk", data_dir)
        if disk is not None:
            disks.append(disk)
    return Storage(media, data, disks)
