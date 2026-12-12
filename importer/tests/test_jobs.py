"""Job runs with a fake downloader and a fake tastebud: new content only, metrics, errors."""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import select

from app.models import JOB_DONE, JOB_FAILED, Download, Job
from app.services import jobs
from app.services.downloader import DownloadedVideo, DownloadError, ListedEntry, Listing
from app.services.tastebud_client import TastebudError


class FakeTastebud:
    def __init__(self) -> None:
        self.registered: list[dict[str, Any]] = []
        self.metrics: list[dict[str, Any]] = []
        self.avatars: list[tuple[str, dict[str, Any]]] = []
        self.fail_register = False
        self.thumbs: list[dict[str, str]] = []
        self.fingerprints: list[dict[str, str]] = []

    def register_video(self, payload: dict[str, Any]) -> dict[str, Any]:
        if self.fail_register:
            raise TastebudError("down")
        self.registered.append(payload)
        return {"id": len(self.registered), "created": True}

    def update_metrics(self, items: list[dict[str, Any]]) -> dict[str, Any]:
        self.metrics.extend(items)
        return {"updated": len(items), "missing": []}

    def set_creator_avatar(self, platform: str, creator: dict[str, Any]) -> dict[str, Any]:
        self.avatars.append((platform, creator))
        return {"updated": True}

    def set_thumbs(self, items: list[dict[str, str]]) -> dict[str, Any]:
        self.thumbs.extend(items)
        return {"updated": len(items)}

    def set_fingerprints(self, items: list[dict[str, str]]) -> dict[str, Any]:
        self.fingerprints.extend(items)
        return {"updated": len(items)}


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
        self.looked_up: list[str] = []  # known before downloading: skipped
        self.views = 1000
        self.avatar: Path | None = None  # the picture fetch_avatar "downloads"
        self.avatar_fetches = 0
        self.with_thumbs = True  # False: the site gives no thumbnail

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

    def fetch_avatar(self, info: dict[str, Any], dest: Path) -> bool:
        self.avatar_fetches += 1
        if self.avatar is None:
            return False
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(self.avatar, dest)
        return True

    def download(self, url: str, workdir: Path, known=None) -> DownloadedVideo | None:
        vid = url.rsplit("/", 1)[1]
        if known is not None and known("youtube", vid):
            self.looked_up.append(vid)
            return None
        if vid in self.errors:
            raise self.errors[vid]
        workdir.mkdir(parents=True, exist_ok=True)
        video = workdir / f"{vid}.mp4"
        shutil.copy(self.clip, video)
        thumb: Path | None = None
        if self.with_thumbs:
            thumb = workdir / f"{vid}.jpg"
            thumb.write_bytes(b"\xff\xd8jpeg")
        self.downloaded.append(vid)
        return DownloadedVideo(_info(vid), "youtube", vid, video, thumb)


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
    assert len(payload["fingerprint"]) == 48  # three frames' hashes, for spotting reposts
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


def test_job_that_keeps_stopping_the_importer_is_failed(factory, settings, h264_clip) -> None:
    with factory() as db:
        job = jobs.create_import_job(db, "https://example.com/x", None)
        job.status = "running"
        job.attempts = 2
        db.commit()
    downloader = FakeDownloader(h264_clip, ["a1"])
    runner = _runner(factory, settings, downloader, FakeTastebud())
    runner.start()
    runner.stop(timeout=30)
    with factory() as db:
        job = db.get(Job, job.id)
        assert job.status == JOB_FAILED
        assert "2 times" in (job.error or "")
    assert downloader.downloaded == []


def test_attempts_counted(factory, settings, h264_clip) -> None:
    runner = _runner(factory, settings, FakeDownloader(h264_clip, ["a1"]), FakeTastebud())
    assert _run(factory, runner).attempts == 1


def test_failed_download_remembered_and_retried_later(
    factory, settings, h264_clip, monkeypatch
) -> None:
    from datetime import timedelta

    from app.models import DOWNLOAD_FAILED

    errors = {"b2": DownloadError("ERROR: Private video")}
    downloader = FakeDownloader(h264_clip, ["a1", "b2"], errors)
    runner = _runner(factory, settings, downloader, FakeTastebud())
    first = _run(factory, runner)
    assert (first.new, first.failed) == (1, 1)
    with factory() as db:
        row = db.scalar(select(Download).where(Download.external_id == "b2"))
        assert (row.status, row.failures) == (DOWNLOAD_FAILED, 1)

    # The next check doesn't try it again.
    second = _run(factory, runner)
    assert (second.new, second.failed, second.skipped) == (0, 0, 2)
    assert downloader.downloaded == ["a1"]

    # A week later it's tried again, and this time it works.
    with factory() as db:
        row = db.scalar(select(Download).where(Download.external_id == "b2"))
        row.failed_at = row.failed_at - timedelta(days=8)
        db.commit()
    del errors["b2"]
    third = _run(factory, runner)
    assert third.new == 1
    with factory() as db:
        row = db.scalar(select(Download).where(Download.external_id == "b2"))
        assert row.status == "ok"
        assert row.file_path == "videos/youtube/b2.mp4"


def test_failed_download_given_up_after_three_tries(factory, settings, h264_clip) -> None:
    from datetime import timedelta

    errors = {"b2": DownloadError("ERROR: Video unavailable")}
    downloader = FakeDownloader(h264_clip, ["b2"], errors)
    runner = _runner(factory, settings, downloader, FakeTastebud())
    for _ in range(4):
        _run(factory, runner)
        with factory() as db:
            row = db.scalar(select(Download).where(Download.external_id == "b2"))
            row.failed_at = row.failed_at - timedelta(days=8)
            db.commit()
    with factory() as db:
        assert db.scalar(select(Download).where(Download.external_id == "b2")).failures == 3
    assert "Giving up" in _last_logs(factory)


def _last_logs(factory) -> str:
    with factory() as db:
        return "".join(j.log for j in db.scalars(select(Job)))


def test_known_video_without_an_id_in_the_listing_is_not_downloaded(
    factory, settings, h264_clip
) -> None:
    class NoIds(FakeDownloader):
        def list(self, url: str, limit: int) -> Listing:
            listing = super().list(url, limit)
            for entry in listing.entries:
                entry.external_id = None
            return listing

    downloader = NoIds(h264_clip, ["a1"])
    runner = _runner(factory, settings, downloader, FakeTastebud())
    assert _run(factory, runner).new == 1
    again = _run(factory, runner)
    assert (again.new, again.skipped) == (0, 1)
    assert downloader.downloaded == ["a1"]
    assert downloader.looked_up == ["a1"]


def test_failure_partway_leaves_no_files(factory, settings, h264_clip, monkeypatch) -> None:
    def broken(*args, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(jobs.metadata, "write_metadata", broken)
    runner = _runner(factory, settings, FakeDownloader(h264_clip, ["a1"]), FakeTastebud())
    job = _run(factory, runner)
    assert job.failed == 1
    media = settings.media_dir
    assert not (media / "videos/youtube/a1.mp4").exists()
    assert not (media / "thumbs/youtube/a1.jpg").exists()
    with factory() as db:
        assert db.scalar(select(Download)).status == "failed"


def test_job_never_left_running_when_saving_its_end_fails(factory, settings, h264_clip) -> None:
    from sqlalchemy.exc import OperationalError

    state = {"failed": False}

    def flaky_factory():
        db = factory()
        real_commit = db.commit

        def commit() -> None:
            finished = any(
                isinstance(o, Job) and o.finished_at is not None for o in db.identity_map.values()
            )
            if finished and not state["failed"]:
                state["failed"] = True
                raise OperationalError("COMMIT", {}, Exception("database is locked"))
            real_commit()

        db.commit = commit
        return db

    downloader = FakeDownloader(h264_clip, ["a1"])
    runner = jobs.JobRunner(
        flaky_factory, settings, FakeTastebud(), downloader_factory=lambda s, log: downloader
    )
    with factory() as db:
        job = jobs.create_import_job(db, "https://www.youtube.com/@andy_cooks/shorts", None)
    runner.run_job(job.id)
    assert state["failed"]
    with factory() as db:
        job = db.get(Job, job.id)
        assert job.status == JOB_DONE
        assert job.finished_at is not None


class SourcesTastebud(FakeTastebud):
    def __init__(self, use_proxy: bool | None) -> None:
        super().__init__()
        self.use_proxy = use_proxy

    def list_sources(self) -> list[dict[str, Any]]:
        if self.use_proxy is None:
            raise TastebudError("down")
        return [
            {
                "id": 1,
                "name": "YouTube",
                "platform": "youtube",
                "base_url": "https://www.youtube.com",
                "use_proxy": self.use_proxy,
            }
        ]


class NetworkSpy(FakeDownloader):
    """Records the proxy setting and whether the thread was allowed to go direct."""

    def __init__(self, clip: Path, settings: Any) -> None:
        super().__init__(clip, ["a1"])
        self.proxy = settings.proxy_url
        self.direct_while_listing: bool | None = None

    def list(self, url: str, limit: int) -> Listing:
        from app.services import netguard

        self.direct_while_listing = netguard.is_direct()
        return super().list(url, limit)


def _spy_run(factory, tmp_path, h264_clip, use_proxy: bool | None, url: str) -> tuple:
    from tests.conftest import make_settings

    settings = make_settings(tmp_path, proxy_url="http://10.38.1.2:8119")
    spies: list[NetworkSpy] = []

    def make(s, log):
        spies.append(NetworkSpy(h264_clip, s))
        return spies[-1]

    runner = jobs.JobRunner(factory, settings, SourcesTastebud(use_proxy), downloader_factory=make)
    job = _run(factory, runner, url=url)
    return job, spies[0]


def test_source_set_to_skip_the_proxy_goes_direct(factory, tmp_path, h264_clip) -> None:
    job, spy = _spy_run(factory, tmp_path, h264_clip, False, "https://m.youtube.com/@x/shorts")
    assert job.status == JOB_DONE, job.log
    assert spy.proxy == ""
    assert spy.direct_while_listing is True
    assert "Network: direct (YouTube is set to skip the proxy)." in job.log


def test_source_using_the_proxy(factory, tmp_path, h264_clip) -> None:
    job, spy = _spy_run(factory, tmp_path, h264_clip, True, "https://www.youtube.com/@x/shorts")
    assert spy.proxy == "http://10.38.1.2:8119"
    assert spy.direct_while_listing is False
    assert "Network: through the proxy." in job.log


def test_unknown_source_or_tastebud_down_uses_the_proxy(factory, tmp_path, h264_clip) -> None:
    _, spy = _spy_run(factory, tmp_path, h264_clip, False, "https://vimeo.com/123")
    assert spy.proxy == "http://10.38.1.2:8119"
    job, spy = _spy_run(factory, tmp_path, h264_clip, None, "https://www.youtube.com/@x/shorts")
    assert spy.proxy == "http://10.38.1.2:8119"
    assert spy.direct_while_listing is False
    assert "couldn't ask tastebud" in job.log


# --- profile pictures -------------------------------------------------------------------


def test_profile_picture_saved_once_and_registered(factory, settings, h264_clip, png_image) -> None:
    tastebud = FakeTastebud()
    downloader = FakeDownloader(h264_clip, ["a1", "b2"])
    downloader.avatar = png_image
    job = _run(factory, _runner(factory, settings, downloader, tastebud))

    assert job.status == JOB_DONE, job.log
    saved = settings.media_dir / "avatars/youtube/UCxyz.jpg"
    assert saved.read_bytes()[:2] == b"\xff\xd8"
    assert downloader.avatar_fetches == 1  # the second video's creator already has one
    assert [p["creator"]["avatar_path"] for p in tastebud.registered] == [
        "avatars/youtube/UCxyz.jpg"
    ] * 2
    meta = json.loads((settings.media_dir / "metadata/youtube/a1.json").read_text())
    assert meta["tastebud"]["creator_avatar"] == "avatars/youtube/UCxyz.jpg"
    assert "Saved the profile picture for Andy Cooks" in job.log
    assert not list(settings.incoming_dir.glob("**/avatar-*"))


def test_profile_picture_failure_does_not_stop_the_import(
    factory, settings, h264_clip, tmp_path
) -> None:
    junk = tmp_path / "junk.img"
    junk.write_bytes(b"<html>nope</html>")
    tastebud = FakeTastebud()
    downloader = FakeDownloader(h264_clip, ["a1", "b2"])
    downloader.avatar = junk
    job = _run(factory, _runner(factory, settings, downloader, tastebud))

    assert (job.status, job.new) == (JOB_DONE, 2)
    assert "Could not save the profile picture for Andy Cooks" in job.log
    assert downloader.avatar_fetches == 1  # not retried for every video
    assert "avatar_path" not in tastebud.registered[0]["creator"]
    assert not (settings.media_dir / "avatars").exists()


def test_profile_pictures_backfilled_for_videos_imported_earlier(
    factory, settings, h264_clip, png_image
) -> None:
    tastebud = FakeTastebud()
    downloader = FakeDownloader(h264_clip, ["a1", "b2"])
    _run(factory, _runner(factory, settings, downloader, tastebud))  # no picture available
    assert not (settings.media_dir / "avatars").exists()

    # Later (e.g. after an update), a fresh importer process sees the same listing.
    downloader.avatar = png_image
    fresh = _runner(factory, settings, downloader, tastebud)
    job = _run(factory, fresh)
    assert (job.new, job.skipped) == (0, 2)
    assert (settings.media_dir / "avatars/youtube/UCxyz.jpg").is_file()
    assert len(tastebud.avatars) == 1
    platform, creator = tastebud.avatars[0]
    assert platform == "youtube"
    assert creator["avatar_path"] == "avatars/youtube/UCxyz.jpg"
    assert creator["external_id"] == "UCxyz"

    _run(factory, fresh)  # already there: nothing more to do
    assert len(tastebud.avatars) == 1


def test_dhash_compares_neighbouring_pixels() -> None:
    from app.services.transcode import TranscodeError, dhash

    rising = bytes(range(9)) * 8  # every pixel darker than the next: all bits 0
    falling = bytes(range(9, 0, -1)) * 8  # every pixel brighter than the next: all 1
    assert dhash(rising) == 0
    assert dhash(falling) == 2**64 - 1
    with pytest.raises(TranscodeError):
        dhash(b"short")


def test_fingerprint_of_a_clip(h264_clip) -> None:
    from app.services.transcode import fingerprint

    first = fingerprint(h264_clip)
    assert len(first) == 48 and int(first, 16) >= 0
    assert fingerprint(h264_clip) == first  # the same clip, the same fingerprint


def test_earlier_downloads_get_fingerprints(factory, settings, h264_clip) -> None:
    tastebud = FakeTastebud()
    runner = jobs.JobRunner(
        factory,
        settings,
        tastebud,
        downloader_factory=lambda s, log: FakeDownloader(h264_clip, ["a1", "b2"]),
        fingerprinter=lambda path: "",  # as if made before fingerprints existed
    )
    _run(factory, runner)
    assert [p["fingerprint"] for p in tastebud.registered] == [None, None]
    with factory() as db:
        for record in db.scalars(select(Download)):
            record.fingerprint = None  # downloaded before the column existed
        db.commit()

    made: list[str] = []

    def fake_print(path: Path) -> str:
        made.append(path.name)
        return f"{len(made):048x}"

    runner.fingerprinter = fake_print
    runner.downloader_factory = lambda s, log: FakeDownloader(h264_clip, [])
    _run(factory, runner)
    assert sorted(made) == ["a1.mp4", "b2.mp4"]
    assert sorted(f["external_id"] for f in tastebud.fingerprints) == ["a1", "b2"]
    with factory() as db:
        assert all(r.fingerprint_sent for r in db.scalars(select(Download)))

    # Nothing left to do: none made or sent again.
    _run(factory, runner)
    assert len(made) == 2 and len(tastebud.fingerprints) == 2
