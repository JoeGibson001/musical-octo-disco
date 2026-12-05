"""Importer API: /api. Bearer token (IMPORTER_API_TOKEN) only."""

from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, ConfigDict, Field

from app.deps import DbDep, SettingsDep, require_api_token
from app.models import Job
from app.services import jobs, tools

router = APIRouter(prefix="/api", tags=["api"], dependencies=[Depends(require_api_token)])


class ImportIn(BaseModel):
    url: str = Field(min_length=8, max_length=2048, pattern=r"^https?://")
    limit: int | None = Field(default=None, ge=1, le=500)


class JobOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    kind: str
    url: str
    max_items: int | None
    watch_id: int | None
    status: str
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    found: int
    new: int
    skipped: int
    failed: int
    metrics_updated: int
    error: str | None


class JobDetailOut(JobOut):
    log: str


@router.get("/status")
def get_status(settings: SettingsDep) -> dict[str, str | None]:
    """Versions of the importer and the tools it uses."""
    return {
        "version": settings.version,
        "yt_dlp": tools.ytdlp_version(),
        "ffmpeg": tools.ffmpeg_version(),
        "deno": tools.deno_version(),
    }


@router.post("/import", response_model=JobOut, status_code=status.HTTP_202_ACCEPTED)
def start_import(body: ImportIn, request: Request, db: DbDep) -> JobOut:
    """One-off download of a single video, channel or playlist."""
    job = jobs.create_import_job(db, body.url, body.limit)
    request.app.state.runner.submit(job.id)
    return JobOut.model_validate(job)


@router.get("/jobs", response_model=list[JobOut])
def list_jobs(db: DbDep, limit: int = 50) -> list[JobOut]:
    return [JobOut.model_validate(j) for j in jobs.list_jobs(db, min(max(limit, 1), 500))]


@router.get("/jobs/{job_id}", response_model=JobDetailOut)
def get_job(job_id: int, db: DbDep) -> JobDetailOut:
    job = db.get(Job, job_id)
    if job is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Job not found.")
    return JobDetailOut.model_validate(job)
