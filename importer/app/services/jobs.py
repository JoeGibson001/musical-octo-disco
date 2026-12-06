"""Import jobs: a single worker thread runs them one at a time.

A job lists a URL, downloads only videos not seen before, writes the files and
metadata JSON to the media volume, registers each video with tastebud, and
sends fresh metrics for videos it already has (while they're younger than
METRICS_REFRESH_DAYS).

Watch jobs (kind "watch") check a watch: the first check takes the most recent
INITIAL_IMPORT_LIMIT videos; later ones stop downloading once they reach a few
videos in a row they already have, but still refresh metrics for the rest of
the listing. When a watch job ends, the watch, its source's rate-limit cooldown
and the day's schedule are updated.
"""

from __future__ import annotations

import logging
import os
import queue
import shutil
import threading
from collections.abc import Callable
from contextlib import ExitStack
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.config import Settings
from app.db import utcnow
from app.models import (
    DOWNLOAD_OK,
    JOB_DONE,
    JOB_FAILED,
    JOB_KIND_IMPORT,
    JOB_KIND_WATCH,
    JOB_QUEUED,
    JOB_RUNNING,
    MEDIA_RECIPE,
    MEDIA_VIDEO,
    Download,
    Job,
    Watch,
)
from app.services import avatars, metadata, netguard, watches
from app.services.downloader import Downloader, DownloadError, ListedEntry, LogFn, YtDlpDownloader
from app.services.recipe_jobs import FetcherFactory, RecipeJobsMixin
from app.services.recipes import YtDlpFetcher
from app.services.tastebud_client import TastebudClient, TastebudError
from app.services.transcode import ProbeResult, TranscodeError, finalise_mp4, frame_thumbnail

log = logging.getLogger(__name__)

MAX_LOG_CHARS = 50_000
OUTDATED_HINT = (
    "yt-dlp may be out of date. Update it from the admin Importer screen "
    "(or rebuild the importer image) and try again."
)

RESTART = -1  # queue marker: restart the importer (to load yt-dlp plugin changes)

DownloaderFactory = Callable[[Settings, LogFn], Downloader]
Finaliser = Callable[[Path, Path], ProbeResult]
# Saves one frame of a video (first path) as a JPEG (second path); TranscodeError if not.
Thumbnailer = Callable[[Path, Path], None]


class _JobLog:
    """Appends timestamped lines to job.log (trimmed from the start if huge)."""

    def __init__(self, job: Job) -> None:
        self.job = job

    def __call__(self, line: str) -> None:
        stamp = utcnow().strftime("%H:%M:%S")
        text = (self.job.log or "") + f"{stamp} {line}\n"
        self.job.log = text[-MAX_LOG_CHARS:]


def create_import_job(
    db: Session,
    url: str,
    max_items: int | None,
    media: str = MEDIA_VIDEO,
    platform: str | None = None,
) -> Job:
    job = Job(
        kind=JOB_KIND_IMPORT,
        url=url,
        max_items=max_items,
        media=media,
        platform=platform,
        status=JOB_QUEUED,
        created_at=utcnow(),
    )
    db.add(job)
    db.commit()
    return job


def list_jobs(db: Session, limit: int = 50) -> list[Job]:
    return list(db.scalars(select(Job).order_by(Job.id.desc()).limit(limit)))


class JobRunner(RecipeJobsMixin):
    def __init__(
        self,
        session_factory: sessionmaker[Session],
        settings: Settings,
        client: TastebudClient,
        downloader_factory: DownloaderFactory = YtDlpDownloader,
        finaliser: Finaliser = finalise_mp4,
        thumbnailer: Thumbnailer = frame_thumbnail,
        fetcher_factory: FetcherFactory = YtDlpFetcher,
        on_restart: Callable[[], None] | None = None,
    ) -> None:
        self.session_factory = session_factory
        self.settings = settings
        self.client = client
        self.downloader_factory = downloader_factory
        self.finaliser = finaliser
        self.thumbnailer = thumbnailer
        self.fetcher_factory = fetcher_factory
        # Videos imported before frame thumbnails existed get one, once per start.
        self._thumbs_backfilled = False
        self._queue: queue.Queue[int | None] = queue.Queue()
        self._thread: threading.Thread | None = None
        self.on_restart = on_restart
        self.restart_pending = False
        # Profile pictures already tried since the importer started (one try per creator).
        self._avatars_tried: set[str] = set()

    # --- worker -----------------------------------------------------------

    def start(self) -> None:
        with self.session_factory() as db:
            for job in db.scalars(select(Job).where(Job.status == JOB_RUNNING)):
                job.status = JOB_QUEUED
                _JobLog(job)("Restarted after the importer stopped mid-job.")
            db.commit()
            pending = list(
                db.scalars(select(Job.id).where(Job.status == JOB_QUEUED).order_by(Job.id))
            )
        for job_id in pending:
            self._queue.put(job_id)
        self._thread = threading.Thread(target=self._work, name="job-runner", daemon=True)
        self._thread.start()

    def stop(self, timeout: float = 5.0) -> None:
        if self._thread is not None:
            self._queue.put(None)
            self._thread.join(timeout)

    def submit(self, job_id: int) -> None:
        self._queue.put(job_id)

    def request_restart(self) -> None:
        """Restart the importer once the jobs already queued have run (yt-dlp loads
        plugins once per process). Docker starts it again; queued jobs carry over."""
        if self.restart_pending:
            return
        self.restart_pending = True
        if self._thread is None or not self._thread.is_alive():
            self._restart()
        else:
            self._queue.put(RESTART)

    def _restart(self) -> None:
        if self.on_restart is None:
            log.warning("A restart was requested, but this importer can't restart itself.")
            return
        log.info("Restarting the importer to load yt-dlp plugin changes.")
        self.on_restart()

    def _work(self) -> None:
        while True:
            job_id = self._queue.get()
            if job_id is None:
                return
            if job_id == RESTART:
                self._restart()
                continue
            try:
                self.run_job(job_id)
            except Exception:  # never let the worker die
                log.exception("Job %s crashed", job_id)

    # --- running a job ----------------------------------------------------

    def run_job(self, job_id: int) -> None:
        with self.session_factory() as db:
            job = db.get(Job, job_id)
            if job is None or job.status != JOB_QUEUED:
                return
            job.status = JOB_RUNNING
            job.started_at = utcnow()
            job_log = _JobLog(job)
            job_log(f"Started: {job.url}")
            db.commit()

            def write_log(line: str) -> None:
                job_log(line)
                db.commit()

            rate_limited = False
            network = ExitStack()
            try:
                settings = self.settings
                if not self._use_proxy(db, job, write_log):
                    network.enter_context(netguard.direct())
                    settings = replace(settings, proxy_url="")
                if job.media == MEDIA_RECIPE:
                    self._run_recipes(db, job, settings, write_log)
                else:
                    self._run_videos(db, job, settings, write_log)
                job.status = JOB_DONE
                write_log(f"Done: {job.new} new, {job.skipped} already had, {job.failed} failed.")
            except DownloadError as exc:
                job.status = JOB_FAILED
                job.error = str(exc)[:2000]
                rate_limited = exc.rate_limited
                write_log(f"Failed: {exc}")
                if rate_limited and job.kind == JOB_KIND_WATCH:
                    write_log(
                        "The site is refusing us (rate limit or bot check); its watches pause."
                    )
                elif rate_limited:
                    write_log("The site is refusing us (rate limit or bot check). Try again later.")
                if exc.maybe_outdated:
                    write_log(OUTDATED_HINT)
                    log.error(OUTDATED_HINT)
            except Exception as exc:
                log.exception("Job %s failed", job_id)
                job.status = JOB_FAILED
                job.error = f"{type(exc).__name__}: {exc}"[:2000]
                write_log(f"Failed: {job.error}")
            finally:
                network.close()
                job.finished_at = utcnow()
                if job.kind == JOB_KIND_WATCH:
                    try:
                        watches.record_result(db, job, self.settings, rate_limited=rate_limited)
                    except Exception:
                        log.exception("Could not record the result of job %s", job.id)
                db.commit()
                shutil.rmtree(self.settings.incoming_dir / f"job{job.id}", ignore_errors=True)

    def _run_videos(self, db: Session, job: Job, settings: Settings, write_log: LogFn) -> None:
        downloader = self.downloader_factory(settings, write_log)
        self._retry_unregistered(db, write_log)
        self._backfill_thumbs(db, write_log)
        limit = job.max_items or self.settings.default_import_limit
        listing = downloader.list(job.url, limit)
        job.found = len(listing.entries)
        write_log(f"Found {job.found} video(s).")
        stop_after = self._stop_after(db, job)
        refresh: list[tuple[Download, dict[str, int | None]]] = []
        seen_in_a_row = 0
        looking = True
        already_had: list[Download] = []
        for entry in listing.entries:
            seen = self._handle_entry(
                db,
                job,
                downloader,
                entry,
                refresh,
                write_log,
                download=looking,
                already_had=already_had,
            )
            seen_in_a_row = seen_in_a_row + 1 if seen else 0
            if looking and stop_after and seen_in_a_row >= stop_after:
                looking = False
                write_log("Reached videos already imported; only refreshing metrics now.")
        self._backfill_avatars(db, job, downloader, already_had, write_log)
        if refresh:
            self._send_metrics(db, job, refresh, write_log)

    def _use_proxy(self, db: Session, job: Job, write_log: LogFn) -> bool:
        """Through the proxy unless this job's source is set to skip it (tastebud's admin).

        Anything unsure (no matching source, tastebud unreachable) uses the proxy.
        """
        if not self.settings.proxy_url:
            return True  # no proxy configured: everything is direct anyway
        try:
            listed = self.client.list_sources()
        except Exception:
            write_log("Network: through the proxy (couldn't ask tastebud about this source).")
            return True
        source_id = None
        if job.watch_id is not None:
            watch = db.get(Watch, job.watch_id)
            source_id = watch.source_id if watch else None
        source = next(
            (s for s in listed if source_id is not None and s.get("id") == source_id), None
        )
        host = watches.bare_host(job.url)
        if source is None and host:
            source = next(
                (s for s in listed if watches.bare_host(s.get("base_url") or "") == host), None
            )
        if source is not None and source.get("use_proxy") is False:
            write_log(f"Network: direct ({source.get('name')} is set to skip the proxy).")
            return False
        write_log("Network: through the proxy.")
        return True

    def _stop_after(self, db: Session, job: Job) -> int | None:
        """Later watch checks stop downloading after this many already-imported videos in a row."""
        if job.kind != JOB_KIND_WATCH or job.watch_id is None:
            return None
        watch = db.get(Watch, job.watch_id)
        if watch is None or not watch.initial_done:
            return None
        return max(1, self.settings.stop_after_seen)

    # --- profile pictures -------------------------------------------------------------

    def _saved_avatar(self, platform: str, info: dict[str, Any]) -> str | None:
        """The creator's picture if it is already on disk."""
        creator = metadata.creator_from_info(info)
        rel = avatars.relative_path(platform, creator) if creator else None
        return rel if rel and (self.settings.media_dir / rel).is_file() else None

    def _ensure_avatar(
        self,
        downloader: Downloader,
        platform: str,
        info: dict[str, Any],
        workdir: Path,
        write_log: LogFn,
    ) -> str | None:
        """The creator's picture, fetching it the first time. Never fails the import."""
        creator = metadata.creator_from_info(info)
        rel = avatars.relative_path(platform, creator) if creator else None
        if creator is None or rel is None:
            return None
        target = self.settings.media_dir / rel
        if target.is_file():
            return rel
        fetch = getattr(downloader, "fetch_avatar", None)
        if fetch is None or rel in self._avatars_tried:
            return None
        self._avatars_tried.add(rel)
        raw = workdir / f"avatar-{metadata.safe_id(target.stem)}.img"
        staging = workdir / f"avatar-{metadata.safe_id(target.stem)}.jpg"
        try:
            if not fetch(info, raw):
                return None
            avatars.to_jpeg(raw, staging)
            target.parent.mkdir(parents=True, exist_ok=True)
            os.replace(staging, target)
        except Exception as exc:
            write_log(f"Could not save the profile picture for {creator['name']}: {exc}")
            return None
        finally:
            raw.unlink(missing_ok=True)
            staging.unlink(missing_ok=True)
        write_log(f"Saved the profile picture for {creator['name']}")
        return rel

    def _backfill_avatars(
        self,
        db: Session,
        job: Job,
        downloader: Downloader,
        records: list[Download],
        write_log: LogFn,
    ) -> None:
        """Pictures for creators whose videos were imported before pictures were saved."""
        workdir = self.settings.incoming_dir / f"job{job.id}"
        done: set[str] = set()
        for record in records:
            if record.status != DOWNLOAD_OK:
                continue
            info = metadata.read_metadata(self.settings.media_dir, record.metadata_path)
            creator = metadata.creator_from_info(info) if info else None
            rel = avatars.relative_path(record.platform, creator) if creator else None
            if info is None or creator is None or rel is None or rel in done:
                continue
            done.add(rel)
            if (self.settings.media_dir / rel).is_file() or rel in self._avatars_tried:
                continue
            if self._ensure_avatar(downloader, record.platform, info, workdir, write_log) is None:
                continue
            try:
                self.client.set_creator_avatar(record.platform, {**creator, "avatar_path": rel})
            except TastebudError as exc:
                write_log(f"Saved, but tastebud did not take the profile picture: {exc}")

    def _young(self, record: Download) -> bool:
        born = record.published_at or record.created_at
        return utcnow() - born <= timedelta(days=self.settings.metrics_refresh_days)

    def _handle_entry(
        self,
        db: Session,
        job: Job,
        downloader: Downloader,
        entry: ListedEntry,
        refresh: list[tuple[Download, dict[str, int | None]]],
        write_log: LogFn,
        *,
        download: bool = True,
        already_had: list[Download] | None = None,
    ) -> bool:
        """Import one listed video. True if it was already imported (seen before)."""
        if entry.platform and entry.external_id:
            existing = self._find_download(db, entry.platform, entry.external_id)
            if existing is not None:
                job.skipped += 1
                if already_had is not None:
                    already_had.append(existing)
                if (
                    existing.status == DOWNLOAD_OK
                    and metadata.has_metrics(entry.metrics)
                    and self._young(existing)
                ):
                    refresh.append((existing, entry.metrics))
                db.commit()
                return True
        if not download:
            return False
        try:
            created = self._import_one(db, job, downloader, entry.url, write_log)
        except DownloadError as exc:
            job.failed += 1
            write_log(f"Could not download {entry.url}: {exc}")
            db.commit()
            if exc.rate_limited:
                raise  # stop the whole job; the source is rate limiting us
            if exc.maybe_outdated:
                write_log(OUTDATED_HINT)
            return False
        except Exception as exc:
            log.exception("Import of %s failed", entry.url)
            job.failed += 1
            write_log(f"Could not import {entry.url}: {type(exc).__name__}: {exc}")
            db.commit()
            return False
        if created:
            job.new += 1
        else:
            job.skipped += 1
        db.commit()
        return not created

    @staticmethod
    def _find_download(db: Session, platform: str, external_id: str) -> Download | None:
        return db.scalar(
            select(Download).where(
                Download.platform == platform, Download.external_id == external_id
            )
        )

    def _import_one(
        self, db: Session, job: Job, downloader: Downloader, url: str, write_log: LogFn
    ) -> bool:
        """Download, finalise and register one video. False if we already had it."""
        workdir = self.settings.incoming_dir / f"job{job.id}"
        downloaded = downloader.download(url, workdir)
        try:
            if self._find_download(db, downloaded.platform, downloaded.external_id) is not None:
                return False
            root = self.settings.media_dir
            paths = metadata.media_paths(downloaded.platform, downloaded.external_id)
            video_path = root / paths.video
            staging = workdir / f"{metadata.safe_id(downloaded.external_id)}.final.mp4"
            probed = self.finaliser(downloaded.video_file, staging)
            video_path.parent.mkdir(parents=True, exist_ok=True)
            os.replace(staging, video_path)

            info = dict(downloaded.info)
            if info.get("width") is None:
                info["width"] = probed.width
            if info.get("height") is None:
                info["height"] = probed.height
            if not info.get("duration"):
                info["duration"] = probed.duration

            has_thumb = downloaded.thumb_file is not None
            if downloaded.thumb_file is not None:
                thumb_path = root / paths.thumb
                thumb_path.parent.mkdir(parents=True, exist_ok=True)
                os.replace(downloaded.thumb_file, thumb_path)
            else:
                # The site gave no thumbnail: take a frame of the video instead.
                has_thumb = self._make_thumb(video_path, root / paths.thumb, write_log)
            avatar = self._ensure_avatar(downloader, downloaded.platform, info, workdir, write_log)

            imported_at = utcnow()
            metadata.write_metadata(
                root,
                paths.metadata,
                info,
                {
                    "job_id": job.id,
                    "watch_id": job.watch_id,
                    "source_url": job.url,
                    "imported_at": imported_at.isoformat(),
                    "metrics_refreshed_at": [],
                    "creator_avatar": avatar,
                },
            )
            record = Download(
                platform=downloaded.platform,
                external_id=downloaded.external_id,
                job_id=job.id,
                title=(info.get("title") or "")[:1024],
                file_path=paths.video,
                metadata_path=paths.metadata,
                status=DOWNLOAD_OK,
                registered=False,
                created_at=imported_at,
                published_at=metadata.published_at(info),
            )
            db.add(record)
            db.commit()
            self._append_archive(downloaded.platform, downloaded.external_id)

            info["_tastebud_has_thumb"] = has_thumb
            info["_tastebud_avatar"] = avatar
            info["_tastebud_fetched_at"] = imported_at.isoformat()
            payload = metadata.build_registration(
                info, paths, downloaded.platform, downloaded.external_id
            )
            self._register(db, record, payload, write_log)
            write_log(
                f"Imported {downloaded.platform}:{downloaded.external_id} {record.title[:80]}"
            )
            return True
        finally:
            for leftover in (downloaded.video_file, downloaded.thumb_file):
                if leftover is not None:
                    Path(leftover).unlink(missing_ok=True)

    def _register(
        self, db: Session, record: Download, payload: dict[str, object], write_log: LogFn
    ) -> None:
        try:
            self.client.register_video(payload)
        except TastebudError as exc:
            write_log(f"Saved, but tastebud did not accept it yet (will retry): {exc}")
            return
        record.registered = True
        db.commit()

    def _make_thumb(self, video: Path, thumb: Path, write_log: LogFn) -> bool:
        try:
            self.thumbnailer(video, thumb)
        except (TranscodeError, OSError) as exc:
            write_log(f"No thumbnail for {video.name}: {exc}")
            return False
        return True

    def _backfill_thumbs(self, db: Session, write_log: LogFn) -> None:
        """Frame thumbnails for earlier downloads that have none, sent to tastebud."""
        if self._thumbs_backfilled:
            return
        self._thumbs_backfilled = True
        root = self.settings.media_dir
        made: list[tuple[Path, dict[str, str]]] = []
        videos = select(Download).where(
            Download.status == DOWNLOAD_OK, Download.media == MEDIA_VIDEO
        )
        for record in db.scalars(videos):
            paths = metadata.media_paths(record.platform, record.external_id)
            thumb, video = root / paths.thumb, root / paths.video
            if thumb.exists() or not video.is_file():
                continue
            if self._make_thumb(video, thumb, write_log):
                item = {
                    "platform": record.platform,
                    "external_id": record.external_id,
                    "thumb_path": paths.thumb,
                }
                made.append((thumb, item))
        if not made:
            return
        try:
            self.client.set_thumbs([item for _, item in made])
        except TastebudError as exc:
            # Try again on the next job: remove the frames so they are made and sent again.
            write_log(f"Made {len(made)} thumbnail(s), but tastebud did not take them: {exc}")
            for thumb, _ in made:
                thumb.unlink(missing_ok=True)
            self._thumbs_backfilled = False
            return
        write_log(f"Made thumbnails for {len(made)} earlier video(s) that had none.")

    def _retry_unregistered(self, db: Session, write_log: LogFn) -> None:
        pending = list(
            db.scalars(
                select(Download).where(
                    Download.registered.is_(False),
                    Download.status == DOWNLOAD_OK,
                    Download.media == MEDIA_VIDEO,
                )
            )
        )
        for record in pending:
            info = metadata.read_metadata(self.settings.media_dir, record.metadata_path)
            if info is None:
                continue
            paths = metadata.media_paths(record.platform, record.external_id)
            info["_tastebud_has_thumb"] = (self.settings.media_dir / paths.thumb).exists()
            info["_tastebud_avatar"] = self._saved_avatar(record.platform, info)
            payload = metadata.build_registration(info, paths, record.platform, record.external_id)
            self._register(db, record, payload, write_log)
            if record.registered:
                write_log(f"Registered earlier download {record.platform}:{record.external_id}")

    def _send_metrics(
        self,
        db: Session,
        job: Job,
        refresh: list[tuple[Download, dict[str, int | None]]],
        write_log: LogFn,
    ) -> None:
        fetched_at: datetime = utcnow()
        items = [
            {
                "platform": record.platform,
                "external_id": record.external_id,
                **metrics,
                "fetched_at": fetched_at.isoformat(),
            }
            for record, metrics in refresh
        ]
        try:
            result = self.client.update_metrics(items)
        except TastebudError as exc:
            write_log(f"Could not send metrics to tastebud: {exc}")
            return
        job.metrics_updated = int(result.get("updated", 0))
        for record, metrics in refresh:
            metadata.update_metadata_metrics(
                self.settings.media_dir, record.metadata_path, metrics, fetched_at
            )
        write_log(f"Refreshed metrics for {job.metrics_updated} video(s).")
        db.commit()

    def _append_archive(self, platform: str, external_id: str) -> None:
        archive = self.settings.archive_file
        archive.parent.mkdir(parents=True, exist_ok=True)
        with archive.open("a", encoding="utf-8") as handle:
            handle.write(f"{platform} {external_id}\n")
