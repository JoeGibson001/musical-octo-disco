"""Recipe jobs: the JobRunner's side for recipe websites (CLAUDE.md section 17).

A recipe job lists a sitemap or page, fetches only pages it has never seen, keeps the
ones with a schema.org Recipe (thumbnail + metadata JSON), registers them with
tastebud, and remembers the rest as "not a recipe" so they're never fetched again.
Watch checks also re-read a few young recipes for fresh ratings and comment counts.
"""

from __future__ import annotations

import os
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import Settings
from app.db import utcnow
from app.models import (
    DOWNLOAD_NOT_RECIPE,
    DOWNLOAD_OK,
    JOB_KIND_WATCH,
    MEDIA_RECIPE,
    Download,
    Job,
    Watch,
)
from app.services import avatars, metadata, recipes
from app.services.downloader import DownloadError, LogFn
from app.services.tastebud_client import TastebudError

if TYPE_CHECKING:
    from app.services.recipes import PageFetcher

FetcherFactory = Callable[[Settings, LogFn], "PageFetcher"]
THUMB_SIDE = 900


def recipe_payload(
    parsed: dict[str, Any],
    platform: str,
    slug: str,
    paths: metadata.MediaPaths,
    has_thumb: bool,
    fetched_at: str,
) -> dict[str, Any]:
    """What tastebud's POST /internal/recipes takes, from the parsed fields."""
    author = parsed.get("author")
    return {
        "platform": platform,
        "external_id": slug,
        "original_url": parsed["url"],
        "title": (parsed.get("title") or slug)[:1024],
        "description": parsed.get("description") or "",
        "creator": {"name": author[:255]} if author else None,
        "thumb_path": paths.thumb if has_thumb else None,
        "metadata_path": paths.metadata,
        "ingredients": list(parsed.get("ingredients") or []),
        "ingredient_tags": list(parsed.get("ingredient_tags") or []),
        "courses": list(parsed.get("courses") or []),
        "cuisines": list(parsed.get("cuisines") or []),
        "categories": list(parsed.get("categories") or []),
        "prep_min": parsed.get("prep_min"),
        "cook_min": parsed.get("cook_min"),
        "total_min": parsed.get("total_min"),
        "servings": parsed.get("servings"),
        "published_at": parsed.get("published_at"),
        "metrics": {
            "rating_value": parsed.get("rating_value"),
            "rating_count": parsed.get("rating_count"),
            "comment_count": parsed.get("comment_count"),
            "fetched_at": fetched_at,
        },
    }


class RecipeJobsMixin:
    """Mixed into JobRunner: uses its settings, client and helpers."""

    settings: Settings
    client: Any
    fetcher_factory: FetcherFactory

    _find_download: Callable[..., Download | None]
    _young: Callable[[Download], bool]

    def _recipe_platform(self, db: Session, job: Job) -> str:
        if job.platform:
            return job.platform
        if job.watch_id is not None:
            watch = db.get(Watch, job.watch_id)
            if watch is not None and watch.platform:
                return watch.platform
        return recipes.platform_for_host(job.url)

    def _recipe_limit(self, db: Session, job: Job) -> int:
        if job.max_items:
            return job.max_items
        if job.kind == JOB_KIND_WATCH and job.watch_id is not None:
            watch = db.get(Watch, job.watch_id)
            if watch is not None and not watch.initial_done:
                return self.settings.recipe_initial_limit
        return self.settings.recipe_check_limit

    def _run_recipes(self, db: Session, job: Job, settings: Settings, write_log: LogFn) -> None:
        fetcher = self.fetcher_factory(settings, write_log)
        try:
            self._retry_unregistered_recipes(db, write_log)
            platform = self._recipe_platform(db, job)
            _single, pages = recipes.list_pages(fetcher, job.url, write_log)
            job.found = len(pages)
            limit = self._recipe_limit(db, job)
            write_log(f"Found {job.found} page(s); importing up to {limit} new recipe(s).")
            db.commit()
            refresh_left = (
                self.settings.recipe_refresh_per_check if job.kind == JOB_KIND_WATCH else 0
            )
            refresh: list[tuple[Download, str]] = []
            attempts = not_recipes = 0
            for page in pages:
                existing = self._find_download(db, platform, page.slug)
                if existing is not None:
                    job.skipped += 1
                    if (
                        existing.status == DOWNLOAD_OK
                        and refresh_left > 0
                        and self._young(existing)
                    ):
                        refresh.append((existing, page.url))
                        refresh_left -= 1
                    continue
                if attempts >= limit:
                    continue
                attempts += 1
                try:
                    created = self._import_recipe(db, job, fetcher, platform, page, write_log)
                except DownloadError as exc:
                    job.failed += 1
                    write_log(f"Could not fetch {page.url}: {exc}")
                    db.commit()
                    if exc.rate_limited:
                        raise
                    continue
                except Exception as exc:
                    job.failed += 1
                    write_log(f"Could not import {page.url}: {type(exc).__name__}: {exc}")
                    db.commit()
                    continue
                if created:
                    job.new += 1
                else:
                    not_recipes += 1
                    job.skipped += 1
                db.commit()
            if not_recipes:
                write_log(
                    f"{not_recipes} page(s) were not recipes (remembered, not fetched again)."
                )
            if refresh:
                self._refresh_recipes(db, job, fetcher, refresh, write_log)
        finally:
            close = getattr(fetcher, "close", None)
            if close is not None:
                close()

    def _import_recipe(
        self,
        db: Session,
        job: Job,
        fetcher: PageFetcher,
        platform: str,
        page: recipes.PageEntry,
        write_log: LogFn,
    ) -> bool:
        """Fetch one page. True if it was a recipe (now imported), False if not a recipe."""
        body = fetcher.text(page.url)
        parsed = recipes.parse_recipe_page(page.url, body)
        now = utcnow()
        paths = metadata.media_paths(platform, page.slug)
        if parsed is None:
            db.add(
                Download(
                    platform=platform,
                    external_id=page.slug,
                    media=MEDIA_RECIPE,
                    job_id=job.id,
                    title=page.url[:1024],
                    file_path="",
                    metadata_path="",
                    status=DOWNLOAD_NOT_RECIPE,
                    registered=True,
                    created_at=now,
                )
            )
            return False

        root = self.settings.media_dir
        has_thumb = self._save_recipe_thumb(job, fetcher, parsed, root / paths.thumb, write_log)
        fields = parsed.parsed()
        metadata.write_metadata(
            root,
            paths.metadata,
            {"recipe": parsed.raw, "article": parsed.article, "parsed": fields},
            {
                "job_id": job.id,
                "watch_id": job.watch_id,
                "source_url": job.url,
                "imported_at": now.isoformat(),
                "metrics_refreshed_at": [],
            },
        )
        record = Download(
            platform=platform,
            external_id=page.slug,
            media=MEDIA_RECIPE,
            job_id=job.id,
            title=parsed.title[:1024],
            file_path="",
            metadata_path=paths.metadata,
            status=DOWNLOAD_OK,
            registered=False,
            created_at=now,
            published_at=parsed.published_at,
        )
        db.add(record)
        db.commit()
        payload = recipe_payload(fields, platform, page.slug, paths, has_thumb, now.isoformat())
        self._register_recipe(db, record, payload, write_log)
        write_log(f"Imported recipe {parsed.title[:80]}")
        return True

    def _save_recipe_thumb(
        self,
        job: Job,
        fetcher: PageFetcher,
        parsed: recipes.RecipePage,
        target: Path,
        write_log: LogFn,
    ) -> bool:
        """The recipe's photo as a JPEG. Never fails the import."""
        if not parsed.image_url:
            return False
        workdir = self.settings.incoming_dir / f"job{job.id}"
        workdir.mkdir(parents=True, exist_ok=True)
        stem = metadata.safe_id(parsed.slug)
        raw = workdir / f"{stem}.img"
        staging = workdir / f"{stem}.jpg"
        try:
            raw.write_bytes(fetcher.binary(parsed.image_url, recipes.MAX_IMAGE_BYTES))
            avatars.to_jpeg(raw, staging, THUMB_SIDE)
            target.parent.mkdir(parents=True, exist_ok=True)
            os.replace(staging, target)
        except DownloadError as exc:
            if exc.rate_limited:
                raise
            write_log(f"No photo for {parsed.title[:60]}: {exc}")
            return False
        except Exception as exc:
            write_log(f"No photo for {parsed.title[:60]}: {exc}")
            return False
        finally:
            raw.unlink(missing_ok=True)
            staging.unlink(missing_ok=True)
        return True

    def _register_recipe(
        self, db: Session, record: Download, payload: dict[str, Any], write_log: LogFn
    ) -> None:
        try:
            self.client.register_recipe(payload)
        except TastebudError as exc:
            write_log(f"Saved, but tastebud did not accept it yet (will retry): {exc}")
            return
        record.registered = True
        db.commit()

    def _retry_unregistered_recipes(self, db: Session, write_log: LogFn) -> None:
        pending = db.scalars(
            select(Download).where(
                Download.registered.is_(False),
                Download.status == DOWNLOAD_OK,
                Download.media == MEDIA_RECIPE,
            )
        )
        for record in list(pending):
            data = metadata.read_metadata(self.settings.media_dir, record.metadata_path)
            parsed = (data or {}).get("parsed")
            if not isinstance(parsed, dict) or not parsed.get("url"):
                continue
            paths = metadata.media_paths(record.platform, record.external_id)
            has_thumb = (self.settings.media_dir / paths.thumb).is_file()
            fetched = (data or {}).get("tastebud", {}).get("imported_at") or utcnow().isoformat()
            payload = recipe_payload(
                parsed, record.platform, record.external_id, paths, has_thumb, fetched
            )
            self._register_recipe(db, record, payload, write_log)
            if record.registered:
                write_log(f"Registered earlier recipe {record.title[:80]}")

    def _refresh_recipes(
        self,
        db: Session,
        job: Job,
        fetcher: PageFetcher,
        refresh: list[tuple[Download, str]],
        write_log: LogFn,
    ) -> None:
        """Re-read young recipes for their latest rating and comment count."""
        items: list[dict[str, Any]] = []
        now: datetime = utcnow()
        for record, url in refresh:
            try:
                parsed = recipes.parse_recipe_page(url, fetcher.text(url))
            except DownloadError as exc:
                write_log(f"Could not refresh {url}: {exc}")
                if exc.rate_limited:
                    raise
                continue
            if parsed is None:
                continue
            metrics = parsed.metrics()
            items.append(
                {
                    "platform": record.platform,
                    "external_id": record.external_id,
                    **metrics,
                    "fetched_at": now.isoformat(),
                }
            )
            data = metadata.read_metadata(self.settings.media_dir, record.metadata_path)
            if data is not None:
                data.setdefault("parsed", {}).update(metrics)
                block = data.pop("tastebud", {})
                block.setdefault("metrics_refreshed_at", []).append(now.isoformat())
                metadata.write_metadata(self.settings.media_dir, record.metadata_path, data, block)
        if not items:
            return
        try:
            result = self.client.update_recipe_metrics(items)
        except TastebudError as exc:
            write_log(f"Could not send fresh ratings to tastebud: {exc}")
            return
        job.metrics_updated += int(result.get("updated", 0))
        write_log(f"Refreshed ratings for {job.metrics_updated} recipe(s).")
