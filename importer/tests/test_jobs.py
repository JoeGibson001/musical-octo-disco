"""Job runs with a fake downloader and a fake tastebud: new content only, metrics, errors."""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.config import Settings
from app.db import create_db_engine, run_migrations
from app.models import JOB_DONE, JOB_FAILED, Download, Job
from app.services import jobs
from app.services.downloader import DownloadedVideo, DownloadError, ListedEntry, Listing
from app.services.tastebud_client import TastebudError


class FakeTastebud:
    def __init__(self) -> None:
        self.registered: list[dict[str, Any]] = []
        self.metrics: list[dict[str, Any]] = []
        self.fail_register = False

    def register_video(self, payload: dict[str, Any]) -> dict[str, Any]:
        if self.fail_register:
            raise TastebudError("down")
        self.registered.append(payload)
        return {"id": len(self.registered), "created": True}

    def update_metrics(self, items: list[dict[str, Any]]) -> dict[str, Any]:
        self.metrics.extend(items)
        return {"updated": len(items), "missing": []}


def _info(vid: str, **extra: Any) -> dict[str, Any]:
    return {
        "id": vid,
        "extractor_key": "Youtube",
        "title": f"Video {vid} #pasta",
        "description": "Recipe:\n1. Boil #italian",
        "webpage_url": f"https://www.youtube.com/shorts/{vid}",
        "uploader_id": "@andy_cooks",
        "channel": "Andy Cooks",
        "channel_id": "UCxyz",
        "tags": ["Cooking"],
        "upload_date": "20261204",
        "view_count": 1000,
        "like_count": 50,
        **extra,
    }


class FakeDownloader:
    def __init__(self, clip: Path, ids: list[str], errors: dict[str, DownloadError] | None = None):
        self.clip = clip
        self.ids = ids
        self.errors = errors or {}
        self.downloaded: list[str] = []
        self.views = 1000

    def list(self, url: str, limit: int) -> Listing:
        entries = [
            ListedEntry(
                url=f"https://www.youtube.com/shorts/{i}",
                platform="youtube",
                external_id=i,
                metrics={"view_count": self.views, "like_count": None},
            )
            for i in self.ids[:limit]
        ]
        return Listing(is_single=False, entries=entries)

    def download(self, url: str, workdir: Path) -> DownloadedVideo:
        vid = url.rsplit("/", 1)[1]
        if vid in self.errors:
            raise self.errors[vid]
        workdir.mkdir(parents=True, exist_ok=True)
        video = workdir / f"{vid}.mp4"
        shutil.copy(self.clip, video)
        thumb = workdir / f"{vid}.jpg"
        thumb.write_bytes(b"\xff\xd8jpeg")
        self.downloaded.append(vid)
        return DownloadedVideo(_info(vid), "youtube", vid, video, thumb)


@pytest.fixture
def factory(settings: Settings) -> sessionmaker[Session]:
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    run_migrations(settings.database_url)
    return sessionmaker(create_db_engine(settings.database_url), expire_on_commit=False)


def _runner(factory, settings, downloader, tastebud) -> jobs.JobRunner:
    return jobs.JobRunner(factory, settings, tastebud, downloader_factory=lambda s, log: downloader)


def _run(factory, runner, url="https://www.youtube.com/@andy_cooks/shorts", limit=None) -> Job:
    with factory() as db:
        job = jobs.create_import_job(db, url, limit)
    runner.run_job(job.id)
    with factory() as db:
        return db.get(Job, job.id)


def test_import_writes_files_and_registers(factory, settings, h264_clip) -> None:
    tastebud = FakeTastebud()
    runner = _runner(factory, settings, FakeDownloader(h264_clip, ["a1", "b2"]), tastebud)
    job = _run(factory, runner)

    assert job.status == JOB_DONE, job.log
    assert (job.found, job.new, job.skipped, job.failed) == (2, 2, 0, 0)
    media = settings.media_dir
    assert (media / "videos/youtube/a1.mp4").is_file()
    assert (media / "thumbs/youtube/a1.jpg").is_file()
    meta = json.loads((media / "metadata/youtube/a1.json").read_text())
    assert meta["id"] == "a1"
    assert meta["tastebud"]["job_id"] == job.id
    assert meta["width"] == 108  # filled in from ffprobe
    assert not (settings.incoming_dir / f"job{job.id}").exists()

    payload = tastebud.registered[0]
    assert payload["platform"] == "youtube"
    assert payload["file_path"] == "videos/youtube/a1.mp4"
    assert payload["thumb_path"] == "thumbs/youtube/a1.jpg"
    assert payload["creator"]["handle"] == "andy_cooks"
    assert payload["tags"] == ["cooking", "pasta", "italian"]
    assert payload["metrics"]["view_count"] == 1000
    assert payload["published_at"].startswith("2026-12-04")
    assert settings.archive_file.read_text().splitlines() == ["youtube a1", "youtube b2"]


def test_second_run_only_new_content_and_refreshes_metrics(factory, settings, h264_clip) -> None:
    tastebud = FakeTastebud()
    downloader = FakeDownloader(h264_clip, ["a1", "b2"])
    runner = _runner(factory, settings, downloader, tastebud)
    _run(factory, runner)

    downloader.ids = ["c3", "a1", "b2"]
    downloader.views = 5000
    job = _run(factory, runner)
    assert (job.found, job.new, job.skipped) == (3, 1, 2)
    assert downloader.downloaded == ["a1", "b2", "c3"]
    assert {m["external_id"] for m in tastebud.metrics} == {"a1", "b2"}
    assert job.metrics_updated == 2
    meta = json.loads((settings.media_dir / "metadata/youtube/a1.json").read_text())
    assert meta["view_count"] == 5000
    assert len(meta["tastebud"]["metrics_refreshed_at"]) == 1


def test_deleted_videos_are_not_fetched_again(factory, settings, h264_clip) -> None:
    downloader = FakeDownloader(h264_clip, ["a1"])
    runner = _runner(factory, settings, downloader, FakeTastebud())
    _run(factory, runner)
    with factory() as db:
        db.scalars(select(Download)).one().status = "deleted"
        db.commit()
    job = _run(factory, runner)
    assert (job.new, job.skipped) == (0, 1)
    assert downloader.downloaded == ["a1"]


def test_limit(factory, settings, h264_clip) -> None:
    runner = _runner(factory, settings, FakeDownloader(h264_clip, ["a", "b", "c"]), FakeTastebud())
    job = _run(factory, runner, limit=2)
    assert (job.found, job.new) == (2, 2)


def test_one_bad_video_does_not_stop_the_job(factory, settings, h264_clip) -> None:
    errors = {"b2": DownloadError("ERROR: Video unavailable")}
    runner = _runner(
        factory, settings, FakeDownloader(h264_clip, ["a1", "b2", "c3"], errors), FakeTastebud()
    )
    job = _run(factory, runner)
    assert job.status == JOB_DONE
    assert (job.new, job.failed) == (2, 1)
    assert "Video unavailable" in job.log


def test_rate_limit_stops_the_job(factory, settings, h264_clip) -> None:
    errors = {"b2": DownloadError("ERROR: HTTP Error 429: Too Many Requests")}
    downloader = FakeDownloader(h264_clip, ["a1", "b2", "c3"], errors)
    job = _run(factory, _runner(factory, settings, downloader, FakeTastebud()))
    assert job.status == JOB_FAILED
    assert "429" in (job.error or "")
    assert downloader.downloaded == ["a1"]  # c3 never attempted


def test_outdated_hint(factory, settings, h264_clip) -> None:
    class Broken(FakeDownloader):
        def list(self, url: str, limit: int) -> Listing:
            raise DownloadError("ERROR: Unable to extract initial data; please report this issue")

    job = _run(factory, _runner(factory, settings, Broken(h264_clip, []), FakeTastebud()))
    assert job.status == JOB_FAILED
    assert "out of date" in job.log


def test_registration_retried_later(factory, settings, h264_clip) -> None:
    tastebud = FakeTastebud()
    tastebud.fail_register = True
    runner = _runner(factory, settings, FakeDownloader(h264_clip, ["a1"]), tastebud)
    job = _run(factory, runner)
    assert job.new == 1
    with factory() as db:
        assert db.scalars(select(Download)).one().registered is False

    tastebud.fail_register = False
    _run(factory, runner)
    with factory() as db:
        assert db.scalars(select(Download)).one().registered is True
    assert tastebud.registered[0]["external_id"] == "a1"
    assert tastebud.registered[0]["thumb_path"] == "thumbs/youtube/a1.jpg"


def test_runner_recovers_interrupted_jobs(factory, settings, h264_clip) -> None:
    with factory() as db:
        job = jobs.create_import_job(db, "https://example.com/x", None)
        job.status = "running"
        db.commit()
    runner = _runner(factory, settings, FakeDownloader(h264_clip, ["a1"]), FakeTastebud())
    runner.start()
    runner.stop(timeout=30)
    with factory() as db:
        job = db.get(Job, job.id)
        assert job.status == JOB_DONE
        assert "Restarted" in job.log
