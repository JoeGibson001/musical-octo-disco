"""Which job found a video, and why it ran: sent to tastebud with each video, and later
for videos downloaded before it was recorded."""

from __future__ import annotations

import json
from typing import Any

from sqlalchemy import select

from app.db import utcnow
from app.models import DOWNLOAD_OK, JOB_DONE, JOB_KIND_WATCH, Download, Job
from app.services import jobs, watches
from tests.test_jobs import FakeDownloader, FakeTastebud, _runner


class Tastebud(FakeTastebud):
    def __init__(self) -> None:
        super().__init__()
        self.origins: list[dict[str, Any]] = []

    def set_origins(self, items: list[dict[str, Any]]) -> dict[str, Any]:
        self.origins.extend(items)
        return {"updated": len(items)}


URL = "https://www.youtube.com/@andy_cooks/shorts"


def test_a_fetch_says_who_asked(factory, settings, h264_clip) -> None:
    tastebud = Tastebud()
    runner = _runner(factory, settings, FakeDownloader(h264_clip, ["a1"]), tastebud)
    with factory() as db:
        job = jobs.create_import_job(db, URL, 5, origin="fetch", requested_by="joe")
    runner.run_job(job.id)
    with factory() as db:
        assert db.get(Job, job.id).status == JOB_DONE
        assert db.scalars(select(Download)).one().origin_sent is True
    assert tastebud.registered[0]["found_by"] == {
        "job_id": job.id,
        "kind": "fetch",
        "label": URL,
        "by": "joe",
        "watch_id": None,
    }
    meta = json.loads((settings.media_dir / "metadata/youtube/a1.json").read_text())
    assert meta["tastebud"]["origin"] == "fetch"
    assert tastebud.origins == []  # nothing from before to catch up on


def test_a_followed_creators_watch(factory, settings, h264_clip) -> None:
    tastebud = Tastebud()
    runner = _runner(factory, settings, FakeDownloader(h264_clip, ["a1"]), tastebud)
    with factory() as db:
        watch = watches.create_watch(
            db, kind="creator", url=URL, name="andy_cooks", origin="follow"
        )
        assert watch.origin == "follow"
        job = watches.create_watch_job(db, watch, settings)
        assert job.origin == "follow"
    runner.run_job(job.id)
    found = tastebud.registered[0]["found_by"]
    assert (found["kind"], found["label"], found["watch_id"]) == ("follow", "@andy_cooks", 1)
    # An unknown origin is a plain watch, and a one-off link is an import.
    with factory() as db:
        other = watches.create_watch(db, kind="tag", url=URL + "x", name="pasta", origin="odd")
        assert other.origin == "watch"
        assert jobs.create_import_job(db, URL, 1, origin="odd").origin == "import"


def test_earlier_downloads_are_caught_up(factory, settings, h264_clip) -> None:
    with factory() as db:
        old = Job(kind=JOB_KIND_WATCH, url=URL, status=JOB_DONE, created_at=utcnow())
        db.add(old)
        db.flush()
        db.add_all(
            [
                Download(
                    platform="youtube",
                    external_id=vid,
                    job_id=job_id,
                    file_path=f"videos/youtube/{vid}.mp4",
                    metadata_path=f"metadata/youtube/{vid}.json",
                    status=DOWNLOAD_OK,
                    registered=True,
                )
                for vid, job_id in (("old1", old.id), ("old2", None))
            ]
        )
        db.commit()
        old_id = old.id
    tastebud = Tastebud()
    runner = _runner(factory, settings, FakeDownloader(h264_clip, []), tastebud)
    with factory() as db:
        job = jobs.create_import_job(db, URL, 1)
    runner.run_job(job.id)
    # From before origins were recorded: a watch job counts as a watch.
    assert tastebud.origins == [
        {
            "platform": "youtube",
            "external_id": "old1",
            "job_id": old_id,
            "kind": "watch",
            "label": URL,
            "by": None,
            "watch_id": None,
        }
    ]
    with factory() as db:
        assert all(d.origin_sent for d in db.scalars(select(Download)))
    # Only once.
    with factory() as db:
        job = jobs.create_import_job(db, URL, 1)
    runner.run_job(job.id)
    assert len(tastebud.origins) == 1
