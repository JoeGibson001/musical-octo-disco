"""Deleting a video's files when an admin deletes it in tastebud (CLAUDE.md section 7).

The download record stays, marked deleted, and so does its line in the yt-dlp
download archive, so watches never fetch the video again.
"""

from __future__ import annotations

import logging
import re

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import Settings
from app.db import utcnow
from app.models import DOWNLOAD_DELETED, Download
from app.services import metadata

log = logging.getLogger(__name__)

_PLATFORM = re.compile(r"^[a-z0-9_]{1,64}$")


class RemovalError(ValueError):
    pass


def delete_video(db: Session, settings: Settings, platform: str, external_id: str) -> list[str]:
    """Delete the video, thumbnail and metadata JSON. Returns the paths removed."""
    if not _PLATFORM.match(platform) or not external_id or len(external_id) > 255:
        raise RemovalError("Unknown video.")
    paths = metadata.media_paths(platform, external_id)
    record = db.scalar(
        select(Download).where(Download.platform == platform, Download.external_id == external_id)
    )
    candidates = {paths.video, paths.thumb, paths.metadata}
    if record is not None:
        candidates |= {record.file_path, record.metadata_path}
    root = settings.media_dir.resolve()
    removed = []
    for rel in sorted(p for p in candidates if p):
        target = (settings.media_dir / rel).resolve()
        if not target.is_relative_to(root) or not target.is_file():
            continue
        target.unlink()
        removed.append(rel)
    if record is None:
        record = Download(
            platform=platform,
            external_id=external_id,
            file_path=paths.video,
            metadata_path=paths.metadata,
            registered=True,
            created_at=utcnow(),
        )
        db.add(record)
    record.status = DOWNLOAD_DELETED
    db.commit()
    log.info("Deleted %s:%s (%d files)", platform, external_id, len(removed))
    return removed
