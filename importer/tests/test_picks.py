"""Movies and TV (Jellyfin sync) and Date ideas (research) jobs. CLAUDE.md section 22."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx

from app.models import MEDIA_JELLYFIN, Job
from app.services import date_research, jobs
from app.services.date_research import ResearchResult, clean_ideas
from app.services.jellyfin import JellyfinClient, item_payload
from app.services.tastebud_client import TastebudError

SERVER = "http://jellyfin.lan:8096"
KEY = "abc123key"


def _items(n: int) -> list[dict[str, Any]]:
    return [
        {
            "Id": f"id{i}",
            "Name": f"Film {i}",
            "Type": "Series" if i % 2 else "Movie",
            "ProductionYear": 2000 + i,
            "Overview": "A film.",
            "Genres": ["Drama", "Comedy"],
            "CommunityRating": 7.5,
            "RunTimeTicks": 6_000_000_000 * 11,
            "DateCreated": "2026-12-01T00:00:00Z",
            "ImageTags": {"Primary": f"tag{i}"},
        }
        for i in range(n)
    ]


def _server(items: list[dict[str, Any]], png: bytes, seen: list[httpx.Request]):
    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if 'Token="' + KEY + '"' not in request.headers.get("Authorization", ""):
            return httpx.Response(401)
        path = request.url.path
        if path == "/System/Info/Public":
            return httpx.Response(
                200, json={"Id": "srv1", "ServerName": "Home", "Version": "10.10"}
            )
        if path == "/Items":
            start = int(request.url.params.get("StartIndex", 0))
            limit = int(request.url.params.get("Limit", 200))
            page = items[start : start + limit]
            return httpx.Response(200, json={"Items": page, "TotalRecordCount": len(items)})
        if path.endswith("/Images/Primary"):
            return httpx.Response(200, content=png, headers={"content-type": "image/png"})
        return httpx.Response(404)

    return httpx.MockTransport(handler)


class FakeTastebud:
    def __init__(self) -> None:
        self.picks: dict[str, dict[str, Any]] = {}
        self.present: list[tuple[str, list[str]]] = []
        self.key: str | None = KEY

    def list_sources(self) -> list[dict[str, Any]]:
        return []

    def source_credentials(self, platform: str) -> dict[str, Any]:
        return {
            "platform": platform,
            "base_url": SERVER,
            "link_url": "https://jf.example.com",
            "api_key": self.key,
            "use_proxy": False,
        }

    def register_pick(self, payload: dict[str, Any]) -> dict[str, Any]:
        created = payload["external_id"] not in self.picks
        self.picks[payload["external_id"]] = payload
        return {"id": len(self.picks), "created": created}

    def picks_present(self, platform: str, ids: list[str]) -> dict[str, Any]:
        self.present.append((platform, ids))
        return {"gone": 0, "back": 0}


def _jellyfin_runner(factory, settings, tastebud, items, png_image, seen):
    transport = _server(items, Path(png_image).read_bytes(), seen)
    return jobs.JobRunner(
        factory,
        settings,
        tastebud,
        jellyfin_factory=lambda url, key, s: JellyfinClient(url, key, transport=transport),
    )


def _sync(factory, runner) -> Job:
    with factory() as db:
        job = jobs.create_import_job(db, SERVER, None, MEDIA_JELLYFIN, "jellyfin")
    runner.run_job(job.id)
    with factory() as db:
        return db.get(Job, job.id)


def test_jellyfin_sync_registers_every_item_with_posters(factory, settings, png_image) -> None:
    tastebud, seen = FakeTastebud(), []
    items = _items(205)  # more than one page
    runner = _jellyfin_runner(factory, settings, tastebud, items, png_image, seen)
    job = _sync(factory, runner)
    assert job.status == "done", job.log
    assert (job.found, job.new) == (205, 205)
    assert len(tastebud.picks) == 205
    pick = tastebud.picks["id0"]
    assert pick["kind"] == "watch"
    assert pick["subtitle"] == "Movie, 2000"
    assert pick["url"] == "https://jf.example.com/web/#/details?id=id0&serverId=srv1"
    assert pick["info"]["runtime_min"] == 110
    assert pick["tags"] == ["drama", "comedy"]
    assert (settings.media_dir / pick["thumb_path"]).is_file()
    assert tastebud.present == [("jellyfin", [f"id{i}" for i in range(205)])]
    assert KEY not in job.log

    # A second sync only sends what changed, and doesn't fetch the posters again.
    seen.clear()
    items[3]["Name"] = "Renamed"
    job = _sync(factory, runner)
    assert job.status == "done", job.log
    assert (job.skipped, job.metrics_updated) == (204, 1)
    assert tastebud.picks["id3"]["title"] == "Renamed"
    assert not [r for r in seen if r.url.path.endswith("/Images/Primary")]


def test_jellyfin_without_a_key_fails_clearly(factory, settings, png_image) -> None:
    tastebud = FakeTastebud()
    tastebud.key = None
    runner = _jellyfin_runner(factory, settings, tastebud, _items(1), png_image, [])
    job = _sync(factory, runner)
    assert job.status == "failed"
    assert "API key" in job.error


def test_jellyfin_wrong_key(factory, settings, png_image) -> None:
    tastebud = FakeTastebud()
    tastebud.key = "wrong"
    runner = _jellyfin_runner(factory, settings, tastebud, _items(1), png_image, [])
    job = _sync(factory, runner)
    assert job.status == "failed"
    assert "refused the API key" in job.error
    assert "wrong" not in job.log


def test_item_payload_for_a_series() -> None:
    item = _items(2)[1]
    payload = item_payload(
        item,
        platform="jellyfin",
        link_url="http://x",
        server_id="s",
        thumb_path=None,
        metadata_path="m.json",
    )
    assert payload["subtitle"] == "Series, 2001"
    assert payload["info"]["type"] == "series"
    assert payload["rating"] == 7.5


# --- date ideas ---------------------------------------------------------------------------

IDEA = {
    "title": "Sunset picnic at Bradleys Head",
    "description": "Pack a picnic and watch the sun set over the harbour.",
    "category": "outdoors",
    "price": "free",
    "when": "Evenings",
    "where": "Bradleys Head, Mosman",
    "address": None,
    "url": "https://example.com/bradleys",
    "image_url": "https://example.com/pic.jpg",
    "starts_on": None,
    "ends_on": None,
    "tags": ["Picnic", "views"],
    "appeal": 8,
}


def test_clean_ideas_checks_what_claude_sent() -> None:
    ideas = clean_ideas(
        {
            "ideas": [
                IDEA,
                IDEA,  # duplicate title
                {"title": "x"},  # too short
                {**IDEA, "title": "Jazz night", "url": "javascript:alert(1)", "appeal": 40,
                 "starts_on": "2026-12-20", "ends_on": "nope", "category": "weird"},
            ]
        }
    )  # fmt: skip
    assert [i["title"] for i in ideas] == ["Sunset picnic at Bradleys Head", "Jazz night"]
    jazz = ideas[1]
    assert jazz["url"] is None
    assert jazz["appeal"] == 10
    assert jazz["category"] == "other"
    assert (jazz["starts_on"], jazz["ends_on"]) == ("2026-12-20", "2026-12-20")
    assert ideas[0]["tags"] == ["picnic", "views"]


def test_prompt_mentions_trip_dates_and_ideas_to_avoid() -> None:
    text = date_research.prompt(
        {
            "place": "Hobart",
            "count": 12,
            "starts_on": "2027-01-03",
            "ends_on": "2027-01-06",
            "avoid": ["MONA"],
            "today": "2026-12-11",
        }
    )
    assert "12 date ideas in or near Hobart" in text
    assert "2027-01-03 to 2027-01-06" in text
    assert "- MONA" in text


def test_research_job_registers_ideas(factory, settings, png_image) -> None:
    tastebud = FakeTastebud()
    calls: list[dict[str, Any]] = []

    def researcher(s):
        def run(params, write_log):
            calls.append(params)
            return ResearchResult(clean_ideas({"ideas": [IDEA]}), 3, 100, 50)

        return run

    def image(url, s):
        return Path(png_image).read_bytes()

    runner = jobs.JobRunner(
        factory, settings, tastebud, researcher_factory=researcher, image_fetcher=image
    )
    params = {
        "platform": "dateideas",
        "area_key": "newtown, sydney",
        "place": "Newtown, Sydney",
        "count": 5,
        "avoid": [],
        "requested_by": "joe",
    }
    with factory() as db:
        job = jobs.create_research_job(db, params)
    runner.run_job(job.id)
    with factory() as db:
        job = db.get(Job, job.id)
    assert job.status == "done", job.log
    assert (job.found, job.new, job.origin) == (1, 1, "research")
    assert calls[0]["place"] == "Newtown, Sydney"
    (pick,) = tastebud.picks.values()
    assert pick["kind"] == "date"
    assert pick["area_key"] == "newtown, sydney"
    assert pick["tags"] == ["outdoors", "picnic", "views"]
    assert pick["info"]["appeal"] == 8
    assert (settings.media_dir / pick["thumb_path"]).is_file()
    stored = json.loads((settings.media_dir / pick["metadata_path"]).read_text())
    assert stored["idea"]["title"] == IDEA["title"]


def test_research_without_a_key_fails_clearly(factory, settings) -> None:
    runner = jobs.JobRunner(factory, settings, FakeTastebud())
    with factory() as db:
        job = jobs.create_research_job(
            db, {"area_key": "a b", "place": "Somewhere", "count": 5, "avoid": []}
        )
    runner.run_job(job.id)
    with factory() as db:
        job = db.get(Job, job.id)
    assert job.status == "failed"
    assert "ANTHROPIC_API_KEY" in job.error


def test_research_api_and_status(client, auth) -> None:
    status = client.get("/api/status", headers=auth).json()
    assert status["claude"] == {
        "ready": False,
        "model": "claude-opus-5-5",
        "spent_month": 0,
        "typical_run": 1.25,
        "cap": 5.0,
    }
    response = client.post(
        "/api/research",
        headers=auth,
        json={"area_key": "newtown, sydney", "place": "Newtown, Sydney", "count": 10},
    )
    assert response.status_code == 202
    body = response.json()
    assert (body["media"], body["origin"]) == ("date", "research")


def test_failed_registration_doesnt_mark_others_gone(factory, settings, png_image) -> None:
    class Flaky(FakeTastebud):
        def register_pick(self, payload):
            if payload["external_id"] == "id1":
                raise TastebudError("down")
            return super().register_pick(payload)

    tastebud = Flaky()
    runner = _jellyfin_runner(factory, settings, tastebud, _items(3), png_image, [])
    job = _sync(factory, runner)
    assert job.failed == 1
    assert tastebud.present == []


def test_page_image_finds_the_preview_picture() -> None:
    from app.services.pick_jobs import page_image

    page = """<html><head>
      <meta name="twitter:image" content="https://cdn.example.com/twitter.jpg">
      <meta content="/images/hero.jpg?w=1200&amp;h=630" property="og:image" />
    </head></html>"""
    assert page_image(page, "https://example.com/venue/") == (
        "https://example.com/images/hero.jpg?w=1200&h=630"
    )
    assert (
        page_image("<meta property='og:image' content='http://10.0.0.5/x.jpg'>", "https://a.b/")
        is None
    )
    assert page_image("<p>no pictures</p>", "https://a.b/") is None


def test_only_public_addresses() -> None:
    from app.services.pick_jobs import is_public_url

    assert is_public_url("https://www.sydneyoperahouse.com/whats-on")
    for url in (
        "http://10.38.1.2:5001/",
        "http://127.0.0.1/",
        "http://192.168.1.10/pic.jpg",
        "http://tastebud:8000/internal/picks",
        "http://localhost/",
        "http://nas.local/x.jpg",
        "file:///etc/passwd",
        "ftp://example.com/x.jpg",
    ):
        assert not is_public_url(url), url


def test_research_falls_back_to_the_page_picture(factory, settings, png_image) -> None:
    tastebud = FakeTastebud()
    no_photo = {**IDEA, "image_url": None}

    def researcher(s):
        return lambda params, write_log: ResearchResult(
            clean_ideas({"ideas": [no_photo]}), 3, 100, 50
        )

    fetched: list[str] = []

    def image(url, s):
        fetched.append(url)
        return Path(png_image).read_bytes()

    def page(url, s):
        assert url == IDEA["url"]
        return '<meta property="og:image" content="/hero.jpg">'

    runner = jobs.JobRunner(
        factory,
        settings,
        tastebud,
        researcher_factory=researcher,
        image_fetcher=image,
        page_fetcher=page,
    )
    with factory() as db:
        job = jobs.create_research_job(
            db, {"area_key": "newtown", "place": "Newtown", "count": 5, "avoid": []}
        )
    runner.run_job(job.id)
    with factory() as db:
        job = db.get(Job, job.id)
    assert job.status == "done", job.log
    assert fetched == ["https://example.com/hero.jpg"]
    (pick,) = tastebud.picks.values()
    assert (settings.media_dir / pick["thumb_path"]).is_file()
    assert "Photos for 1 of 1 idea(s)." in job.log


def test_cost_of_a_run() -> None:
    from app.services.claude_budget import cost_of

    # The first real run: 197,027 input and 9,518 output tokens, 20 searches.
    cost = cost_of("claude-opus-5-5", input_tokens=197_027, output_tokens=9_518, searches=20)
    assert round(cost, 2) == 1.18
    # A model we don't know is costed like the dearest one.
    assert cost_of("claude-new", input_tokens=1_000_000) == 8.0


def _spent(factory, *costs: float) -> None:
    from app.models import ORIGIN_RESEARCH

    with factory() as db:
        for cost in costs:
            db.add(Job(kind="import", media="date", url="u", origin=ORIGIN_RESEARCH, cost_usd=cost))
        db.commit()


def test_monthly_cap(factory, client, auth) -> None:
    import pytest

    from app.services import claude_budget

    _spent(factory, 1.2, 1.3)
    with factory() as db:
        assert claude_budget.month_spend(db) == 2.5
        claude_budget.check(db, 5)  # 2.50 + 1.25 a run fits in US$5
        _spent(factory, 1.4)  # 3.90 spent, runs average 1.30: the next could pass US$5
        with pytest.raises(claude_budget.BudgetError, match=r"US\$3\.90 of US\$5 spent"):
            claude_budget.check(db, 5)
        claude_budget.check(db, 10)
        with pytest.raises(claude_budget.BudgetError):
            claude_budget.check(db, 0)
    refused = client.post(
        "/api/research",
        headers=auth,
        json={"area_key": "newtown", "place": "Newtown", "count": 10, "monthly_cap": 5},
    )
    assert refused.status_code == 409
    assert "budget is used" in refused.json()["detail"]
    assert client.get("/api/status", headers=auth).json()["claude"]["spent_month"] == 3.9


def test_research_job_records_its_cost(factory, settings) -> None:
    def researcher(s):
        def run(params, write_log):
            error = date_research.ResearchError("Claude finished without saving any ideas.")
            error.cost = 0.42
            raise error

        return run

    runner = jobs.JobRunner(factory, settings, FakeTastebud(), researcher_factory=researcher)
    with factory() as db:
        job = jobs.create_research_job(
            db, {"area_key": "a b", "place": "Somewhere", "count": 5, "avoid": []}
        )
    runner.run_job(job.id)
    with factory() as db:
        job = db.get(Job, job.id)
    assert job.status == "failed"
    assert job.cost_usd == 0.42
