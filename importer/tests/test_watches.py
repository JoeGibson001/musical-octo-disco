"""Phase 6: watches, the daily schedule, rate-limit cooldowns and metric refreshes."""

from __future__ import annotations

import random
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from itertools import pairwise
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.config import Settings
from app.models import (
    JOB_DONE,
    JOB_FAILED,
    SLOT_DONE,
    SLOT_PENDING,
    SLOT_QUEUED,
    SLOT_SKIPPED,
    Cooldown,
    Download,
    Job,
    ScheduleSlot,
    Watch,
)
from app.services import schedule, watches
from app.services.downloader import DownloadError, ListedEntry, Listing
from tests.test_jobs import FakeDownloader, FakeTastebud, _runner

SYDNEY = ZoneInfo("Australia/Sydney")


# --- planning --------------------------------------------------------------------------------


def test_plan_day_spaces_evenly_with_small_jitter() -> None:
    start = datetime(2026, 12, 5, 13, 0, tzinfo=UTC)
    end = start + timedelta(hours=24)
    plan = schedule.plan_day(range(1, 9), start, end, random.Random(1))
    assert sorted(w for w, _ in plan) == list(range(1, 9))
    interval = timedelta(hours=3)
    for i, (_, run_at) in enumerate(plan):
        slot_start = start + interval * i
        assert slot_start <= run_at <= slot_start + interval * 0.1
    assert [t for _, t in plan] == sorted(t for _, t in plan)


def test_plan_day_shuffles_differently_each_day() -> None:
    start = datetime(2026, 12, 5, 13, 0, tzinfo=UTC)
    end = start + timedelta(hours=24)
    orders = {
        tuple(w for w, _ in schedule.plan_day(range(10), start, end, random.Random(seed)))
        for seed in range(5)
    }
    assert len(orders) > 1
    assert schedule.plan_day([], start, end, random.Random()) == []


def test_largest_gap() -> None:
    start = datetime(2026, 12, 5, 0, 0, tzinfo=UTC)
    end = start + timedelta(hours=24)
    times = [start + timedelta(hours=h) for h in (2, 4, 16)]
    assert schedule.largest_gap(times, start, end) == start + timedelta(hours=10)
    assert schedule.largest_gap([], start, end) == start + timedelta(hours=12)
    # Times outside the window don't count.
    assert schedule.largest_gap([end + timedelta(hours=1)], start, end) == start + timedelta(
        hours=12
    )


def test_day_bounds_follow_sydney_time_and_dst() -> None:
    start, end = schedule.day_bounds(date(2026, 12, 5), SYDNEY)
    assert start == datetime(2026, 12, 4, 13, 0, tzinfo=UTC)  # midnight AEDT
    assert end - start == timedelta(hours=24)
    start, end = schedule.day_bounds(date(2026, 10, 4), SYDNEY)  # clocks go forward
    assert end - start == timedelta(hours=23)


# --- the schedule in the database ------------------------------------------------------------

NOW = datetime(2026, 12, 4, 13, 0, 30, tzinfo=UTC)  # 00:00:30 on 5 Dec in Sydney


def add_watch(db, name: str, platform: str = "youtube", enabled: bool = True) -> Watch:
    return watches.create_watch(
        db,
        kind="creator",
        url=f"https://www.youtube.com/@{name}/shorts",
        name=name,
        platform=platform,
        enabled=enabled,
    )


def slots(db) -> list[ScheduleSlot]:
    return list(db.scalars(select(ScheduleSlot).order_by(ScheduleSlot.run_at)))


def test_build_day_plans_enabled_watches_once(factory, settings: Settings) -> None:
    with factory() as db:
        ids = [add_watch(db, f"cook{i}").id for i in range(4)]
        add_watch(db, "off", enabled=False)
        schedule.build_day(db, settings, NOW, random.Random(3), from_midnight=True)
        planned = slots(db)
        assert sorted(s.watch_id for s in planned) == ids
        assert {s.day for s in planned} == {"2026-12-05"}
        gaps = [b.run_at - a.run_at for a, b in pairwise(planned)]
        assert all(timedelta(hours=5) < g < timedelta(hours=7) for g in gaps)
        # Planning again doesn't duplicate, and ensure_today leaves it alone.
        assert schedule.ensure_today(db, settings, NOW) is False
        assert len(slots(db)) == 4


def test_mid_day_start_spreads_over_the_rest_of_the_day(factory, settings: Settings) -> None:
    now = datetime(2026, 12, 5, 1, 0, tzinfo=UTC)  # 12:00 in Sydney
    with factory() as db:
        add_watch(db, "a")
        add_watch(db, "b")
        assert schedule.ensure_today(db, settings, now) is True
        planned = slots(db)
        _, end = schedule.day_bounds(date(2026, 12, 5), SYDNEY)
        assert all(now <= s.run_at < end for s in planned)
        assert planned[1].run_at - planned[0].run_at > timedelta(hours=5)


def test_new_watch_goes_into_the_largest_gap(factory, settings: Settings) -> None:
    with factory() as db:
        add_watch(db, "a")
        schedule.build_day(db, settings, NOW, random.Random(1), from_midnight=True)
        new = add_watch(db, "b")
        slot = schedule.add_to_today(db, settings, new, NOW)
        first = slots(db)[0]
        _, end = schedule.day_bounds(date(2026, 12, 5), SYDNEY)
        assert slot is not None
        assert slot.run_at == first.run_at + (end - first.run_at) / 2
        # Adding again keeps the one slot.
        assert schedule.add_to_today(db, settings, new, NOW).id == slot.id


def test_tick_runs_due_checks_one_at_a_time(factory, settings: Settings) -> None:
    with factory() as db:
        a = add_watch(db, "a")
        b = add_watch(db, "b")
        for s in schedule.build_day(db, settings, NOW, random.Random(1), from_midnight=True):
            s.run_at = NOW + timedelta(minutes=1)  # both due soon
        db.commit()
        assert schedule.tick(db, settings, NOW) is None  # not yet due
        later = NOW + timedelta(minutes=2)
        job_id = schedule.tick(db, settings, later)
        assert job_id is not None
        assert schedule.tick(db, settings, later) is None  # one at a time
        job = db.get(Job, job_id)
        assert job.kind == "watch"
        assert job.watch_id in (a.id, b.id)
        assert job.max_items == settings.default_import_limit  # first check
        statuses = sorted(s.status for s in slots(db))
        assert statuses == [SLOT_PENDING, SLOT_QUEUED]


def test_disabled_watches_are_skipped(factory, settings: Settings) -> None:
    with factory() as db:
        w = add_watch(db, "a")
        schedule.build_day(db, settings, NOW, random.Random(1), from_midnight=True)
        w.enabled = False
        db.commit()
        assert schedule.tick(db, settings, NOW + timedelta(days=0, hours=23)) is None
        assert slots(db)[0].status == SLOT_SKIPPED


def test_previous_days_pending_checks_are_skipped(factory, settings: Settings) -> None:
    with factory() as db:
        add_watch(db, "a")
        schedule.build_day(db, settings, NOW, random.Random(1), from_midnight=True)
        schedule.build_day(
            db, settings, NOW + timedelta(days=1), random.Random(2), from_midnight=True
        )
        by_day = {(s.day, s.status) for s in slots(db)}
        assert by_day == {("2026-12-05", SLOT_SKIPPED), ("2026-12-06", SLOT_PENDING)}


# --- running watch checks ---------------------------------------------------------------------


def run_watch(factory, settings, runner, watch_id: int) -> Job:
    with factory() as db:
        job = watches.create_watch_job(db, db.get(Watch, watch_id), settings)
    runner.run_job(job.id)
    with factory() as db:
        return db.get(Job, job.id)


def test_watch_check_updates_the_watch_and_slot(factory, settings: Settings, h264_clip) -> None:
    downloader = FakeDownloader(h264_clip, ["a1", "b2"])
    runner = _runner(factory, settings, downloader, FakeTastebud())
    with factory() as db:
        w = add_watch(db, "andy_cooks")
        schedule.build_day(db, settings, NOW, random.Random(1), from_midnight=True)
        job_id = schedule.tick(db, settings, NOW + timedelta(hours=23))
    runner.run_job(job_id)
    with factory() as db:
        watch = db.get(Watch, w.id)
        assert watch.initial_done is True
        assert (watch.last_status, watch.last_found, watch.last_new, watch.total_new) == (
            JOB_DONE,
            2,
            2,
            2,
        )
        assert watch.last_job_id == job_id
        assert slots(db)[0].status == SLOT_DONE
        # Later checks look WATCH_CHECK_LIMIT deep.
        assert watches.create_watch_job(db, watch, settings).max_items == settings.watch_check_limit


class DepthDownloader(FakeDownloader):
    """Remembers how deep each listing asked for."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.depths: list[int] = []

    def list(self, url: str, limit: int) -> Listing:
        self.depths.append(limit)
        return super().list(url, limit)


def test_later_checks_look_past_videos_they_have(factory, settings: Settings, h264_clip) -> None:
    downloader = FakeDownloader(h264_clip, ["s1", "s2", "s3"])
    runner = _runner(factory, settings, downloader, FakeTastebud())
    with factory() as db:
        w = add_watch(db, "andy_cooks")
    assert run_watch(factory, settings, runner, w.id).new == 3
    # New at the top, then three already imported, then an old one we never had.
    downloader.ids = ["n1", "s1", "s2", "s3", "old"]
    job = run_watch(factory, settings, runner, w.id)
    assert job.status == JOB_DONE, job.log
    assert job.new == 2
    assert {"n1", "old"} <= set(downloader.downloaded)
    assert "Reached the end of the listing" in job.log


def test_checks_list_further_back_until_enough_new(factory, settings: Settings, h264_clip) -> None:
    settings = replace(settings, default_import_limit=2, watch_check_limit=2, watch_scan_max=8)
    downloader = DepthDownloader(h264_clip, ["s1", "s2", "s3"])
    runner = _runner(factory, settings, downloader, FakeTastebud())
    with factory() as db:
        w = add_watch(db, "andy_cooks")
    run_watch(factory, settings, runner, w.id)  # takes s1, s2
    run_watch(factory, settings, runner, w.id)  # s3, at depth 4
    # A site that rarely posts: everything at the top is old news.
    downloader.ids = ["s1", "s2", "s3", "o1", "o2", "o3", "o4"]
    downloader.depths = []
    downloader.downloaded = []
    job = run_watch(factory, settings, runner, w.id)
    assert job.status == JOB_DONE, job.log
    assert downloader.depths == [2, 4, 8]
    assert downloader.downloaded == ["o1", "o2"]  # stops at WATCH_CHECK_LIMIT new
    assert job.new == 2
    assert "Found 2 new" in job.log


def test_checks_stop_at_the_scan_max(factory, settings: Settings, h264_clip) -> None:
    settings = replace(settings, default_import_limit=10, watch_check_limit=2, watch_scan_max=6)
    downloader = DepthDownloader(h264_clip, [f"s{i}" for i in range(6)])
    runner = _runner(factory, settings, downloader, FakeTastebud())
    with factory() as db:
        w = add_watch(db, "andy_cooks")
    assert run_watch(factory, settings, runner, w.id).new == 6
    downloader.ids = [*downloader.ids, "old"]
    downloader.depths = []
    job = run_watch(factory, settings, runner, w.id)
    assert job.status == JOB_DONE, job.log
    assert downloader.depths == [2, 4, 6]
    assert "old" not in downloader.downloaded
    assert "WATCH_SCAN_MAX" in job.log


def test_one_off_imports_never_stop_early(factory, settings: Settings, h264_clip) -> None:
    from app.services import jobs

    downloader = FakeDownloader(h264_clip, ["s1", "s2", "s3"])
    runner = _runner(factory, settings, downloader, FakeTastebud())
    with factory() as db:
        jobs.create_import_job(db, "https://x.invalid", None)
    runner.run_job(1)
    downloader.ids = ["s1", "s2", "s3", "old"]
    with factory() as db:
        job = jobs.create_import_job(db, "https://x.invalid", None)
    runner.run_job(job.id)
    assert "old" in downloader.downloaded


def test_metrics_only_refreshed_for_young_videos(factory, settings: Settings, h264_clip) -> None:
    tastebud = FakeTastebud()
    downloader = FakeDownloader(h264_clip, ["young", "old"])
    runner = _runner(factory, settings, downloader, tastebud)
    with factory() as db:
        w = add_watch(db, "andy_cooks")
    run_watch(factory, settings, runner, w.id)
    with factory() as db:
        old = db.scalar(select(Download).where(Download.external_id == "old"))
        old.published_at = datetime.now(UTC) - timedelta(days=settings.metrics_refresh_days + 1)
        young = db.scalar(select(Download).where(Download.external_id == "young"))
        assert young.published_at is not None  # taken from upload_date
        young.published_at = datetime.now(UTC) - timedelta(days=1)
        db.commit()
    downloader.views = 5000
    job = run_watch(factory, settings, runner, w.id)
    assert [m["external_id"] for m in tastebud.metrics] == ["young"]
    assert job.metrics_updated == 1


class RateLimitedDownloader(FakeDownloader):
    def list(self, url: str, limit: int) -> Listing:
        raise DownloadError("ERROR: [youtube] HTTP Error 429: Too Many Requests")


def test_rate_limit_puts_the_source_in_a_doubling_cooldown(
    factory, settings: Settings, h264_clip
) -> None:
    runner = _runner(factory, settings, RateLimitedDownloader(h264_clip, []), FakeTastebud())
    with factory() as db:
        a = add_watch(db, "a")
        b = add_watch(db, "b")
        other = add_watch(db, "c", platform="tiktok")
    start = datetime.now(UTC)
    job = run_watch(factory, settings, runner, a.id)
    assert job.status == JOB_FAILED
    with factory() as db:
        cd = db.get(Cooldown, "youtube")
        assert cd.strikes == 1
        assert cd.until - start == pytest.approx(timedelta(hours=2), abs=timedelta(minutes=1))
        assert db.get(Watch, a.id).initial_done is False
        # The other YouTube watch is skipped; TikTok isn't.
        schedule.ensure_today(db, settings, start)
        today = schedule.local_day(start, SYDNEY).isoformat()
        for watch_id, minutes in ((b.id, 2), (other.id, 1)):  # b is due first
            for slot in db.scalars(select(ScheduleSlot).where(ScheduleSlot.watch_id == watch_id)):
                slot.run_at = start - timedelta(minutes=minutes)
                assert slot.day == today
        db.commit()
        job_id = schedule.tick(db, settings, start)
        assert db.get(Job, job_id).watch_id == other.id
        skipped = db.scalar(select(ScheduleSlot).where(ScheduleSlot.watch_id == b.id))
        assert skipped is not None
        assert skipped.status == SLOT_SKIPPED
        assert "cooling down" in skipped.note
        db.get(Job, job_id).status = JOB_DONE
        db.commit()
    run_watch(factory, settings, runner, a.id)
    with factory() as db:
        assert db.get(Cooldown, "youtube").strikes == 2
        assert db.get(Cooldown, "youtube").until - start > timedelta(hours=3.9)


def test_success_clears_strikes(factory, settings: Settings, h264_clip) -> None:
    with factory() as db:
        w = add_watch(db, "a")
        watches.strike(db, "youtube", "429", settings, datetime.now(UTC) - timedelta(hours=5))
        db.commit()
    runner = _runner(factory, settings, FakeDownloader(h264_clip, ["a1"]), FakeTastebud())
    run_watch(factory, settings, runner, w.id)
    with factory() as db:
        assert db.get(Cooldown, "youtube").strikes == 0


def test_source_key_for_url_watches(factory) -> None:
    with factory() as db:
        w = watches.create_watch(db, kind="url", url="https://m.example.com/playlist?id=1")
        assert watches.source_key(w) == "example.com"
        assert w.label == "https://m.example.com/playlist?id=1"
        with pytest.raises(watches.WatchError):
            watches.create_watch(db, kind="url", url="https://m.example.com/playlist?id=1")
        with pytest.raises(watches.WatchError):
            watches.create_watch(db, kind="tag", url="https://example.com/t")


# --- API ------------------------------------------------------------------------------------


class NoRunner:
    def __init__(self) -> None:
        self.submitted: list[int] = []

    def submit(self, job_id: int) -> None:
        self.submitted.append(job_id)

    def stop(self) -> None:
        pass


def test_watch_api(client: TestClient, auth: dict[str, str]) -> None:
    runner = NoRunner()
    client.app.state.runner = runner
    body = {
        "kind": "creator",
        "url": "https://www.youtube.com/@andy_cooks/shorts",
        "name": "andy_cooks",
        "platform": "youtube",
        "source_id": 1,
    }
    made = client.post("/api/watches", json=body, headers=auth)
    assert made.status_code == 201, made.text
    watch = made.json()
    assert watch["label"] == "@andy_cooks"
    assert watch["source_key"] == "youtube"
    assert watch["next_run_at"] is not None
    assert client.post("/api/watches", json=body, headers=auth).status_code == 400

    day = client.get("/api/schedule", headers=auth).json()
    assert day["timezone"] == "Australia/Sydney"
    assert [s["label"] for s in day["slots"]] == ["@andy_cooks"]

    off = client.patch(f"/api/watches/{watch['id']}", json={"enabled": False}, headers=auth)
    assert off.json()["next_run_at"] is None
    on = client.patch(f"/api/watches/{watch['id']}", json={"enabled": True}, headers=auth)
    assert on.json()["next_run_at"] is not None

    check = client.post(f"/api/watches/{watch['id']}/check", headers=auth)
    assert check.status_code == 202
    assert runner.submitted == [check.json()["id"]]
    assert client.post(f"/api/watches/{watch['id']}/check", headers=auth).status_code == 409
    assert client.get("/api/watches", headers=auth).json()[0]["checking"] is True

    assert client.delete(f"/api/watches/{watch['id']}", headers=auth).status_code == 204
    assert client.get("/api/watches", headers=auth).json() == []
    assert client.delete(f"/api/watches/{watch['id']}", headers=auth).status_code == 404


def test_check_now_refuses_during_cooldown(
    client: TestClient, auth: dict[str, str], settings: Settings
) -> None:
    client.app.state.runner = NoRunner()
    made = client.post(
        "/api/watches",
        json={
            "kind": "url",
            "url": "https://www.youtube.com/playlist?list=x",
            "platform": "youtube",
        },
        headers=auth,
    ).json()
    with client.app.state.sessionmaker() as db:
        watches.strike(db, "youtube", "HTTP Error 429", settings)
        db.commit()
    response = client.post(f"/api/watches/{made['id']}/check", headers=auth)
    assert response.status_code == 409
    assert "cooling down" in response.json()["detail"]
    cooldowns = client.get("/api/schedule", headers=auth).json()["cooldowns"]
    assert [c["source_key"] for c in cooldowns] == ["youtube"]

    # Reset: the watch can be checked straight away, and strikes start again from zero.
    assert client.delete("/api/cooldowns/youtube", headers=auth).status_code == 204
    assert client.get("/api/schedule", headers=auth).json()["cooldowns"] == []
    with client.app.state.sessionmaker() as db:
        assert watches.strike(db, "youtube", "429", settings).strikes == 1
        db.rollback()
    assert client.post(f"/api/watches/{made['id']}/check", headers=auth).status_code == 202
    assert client.delete("/api/cooldowns/youtube", headers=auth).status_code == 404


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("GET", "/api/watches"),
        ("POST", "/api/watches"),
        ("PATCH", "/api/watches/1"),
        ("DELETE", "/api/watches/1"),
        ("POST", "/api/watches/1/check"),
        ("GET", "/api/schedule"),
        ("DELETE", "/api/cooldowns/youtube"),
    ],
)
def test_watch_api_needs_the_token(client: TestClient, method: str, path: str) -> None:
    assert client.request(method, path).status_code == 401


def test_listing_entries_are_listed_entries() -> None:
    # Guard for the fake downloaders above: they build real ListedEntry objects.
    entry = ListedEntry(url="u", platform="youtube", external_id="x")
    assert entry.metrics == {}


def test_watch_name_and_url_can_change(client: TestClient, auth: dict[str, str]) -> None:
    client.app.state.runner = NoRunner()
    first = {"kind": "url", "url": "https://www.youtube.com/playlist?list=a", "platform": "youtube"}
    other = {"kind": "url", "url": "https://www.youtube.com/playlist?list=b"}
    made = client.post("/api/watches", json=first, headers=auth).json()
    client.post("/api/watches", json=other, headers=auth)
    with client.app.state.sessionmaker() as db:
        db.get(Watch, made["id"]).initial_done = True
        db.commit()
    path = f"/api/watches/{made['id']}"

    renamed = client.patch(path, json={"label": "  Pasta playlist "}, headers=auth).json()
    assert renamed["label"] == "Pasta playlist"
    assert renamed["platform"] == "youtube"  # unchanged without a new URL
    assert client.patch(path, json={"label": " "}, headers=auth).status_code == 400

    new_url = "https://redgifs.com/users/someone"
    moved = client.patch(
        path, json={"url": new_url, "platform": "redgifs", "source_id": 3}, headers=auth
    ).json()
    assert (moved["url"], moved["platform"], moved["source_id"]) == (new_url, "redgifs", 3)
    assert moved["initial_done"] is False  # starts again like a new watch
    assert moved["label"] == "Pasta playlist"

    unknown = client.patch(
        path,
        json={"url": "https://example.com/videos", "platform": None, "source_id": None},
        headers=auth,
    ).json()
    assert (unknown["platform"], unknown["source_id"], unknown["source_key"]) == (
        None,
        None,
        "example.com",
    )
    taken = client.patch(path, json={"url": other["url"]}, headers=auth)
    assert taken.status_code == 400
    assert "already watched" in taken.json()["detail"]
    assert client.patch(path, json={"url": "ftp://x.example"}, headers=auth).status_code == 422


def test_automatic_name_follows_a_new_url(client: TestClient, auth: dict[str, str]) -> None:
    client.app.state.runner = NoRunner()
    body = {"kind": "url", "url": "https://example.com/a"}
    made = client.post("/api/watches", json=body, headers=auth).json()
    assert made["label"] == "https://example.com/a"
    path = f"/api/watches/{made['id']}"
    moved = client.patch(path, json={"url": "https://example.com/b"}, headers=auth).json()
    assert moved["label"] == "https://example.com/b"
    client.patch(path, json={"label": "Mine"}, headers=auth)
    kept = client.patch(path, json={"url": "https://example.com/c"}, headers=auth).json()
    assert kept["label"] == "Mine"


def test_a_new_url_on_a_recipe_site_switches_the_watch_to_recipes(
    client: TestClient, auth: dict[str, str]
) -> None:
    client.app.state.runner = NoRunner()
    body = {"kind": "url", "url": "https://example.com/a"}
    made = client.post("/api/watches", json=body, headers=auth).json()
    assert made["media"] == "video"
    path = f"/api/watches/{made['id']}"
    change = {"url": "https://recipes.example/sitemap_index.xml", "media": "recipe"}
    assert client.patch(path, json=change, headers=auth).json()["media"] == "recipe"
    # Renaming alone keeps it.
    assert client.patch(path, json={"label": "Recipes"}, headers=auth).json()["media"] == "recipe"
