"""Importer API: /api. Bearer token (IMPORTER_API_TOKEN) only."""

from __future__ import annotations

from fastapi import APIRouter, Depends

from app.deps import SettingsDep, require_api_token
from app.services import tools

router = APIRouter(prefix="/api", tags=["api"], dependencies=[Depends(require_api_token)])


@router.get("/status")
def status(settings: SettingsDep) -> dict[str, str | None]:
    """Versions of the importer and the tools it uses."""
    return {
        "version": settings.version,
        "yt_dlp": tools.ytdlp_version(),
        "ffmpeg": tools.ffmpeg_version(),
    }
