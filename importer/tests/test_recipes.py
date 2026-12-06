"""Recipe pages, sitemaps and recipe jobs (fake fetcher, fake tastebud)."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import select

from app.models import (
    DOWNLOAD_NOT_RECIPE,
    DOWNLOAD_OK,
    JOB_DONE,
    JOB_FAILED,
    MEDIA_RECIPE,
    Download,
    Job,
    Watch,
)
from app.services import jobs, recipes, watches
from app.services.downloader import DownloadError
from app.services.tastebud_client import TastebudError
from tests.recipe_pages import SITE, article_html, recipe_html, sitemap_index, urlset

# --- parsing -------------------------------------------------------------------------------


def test_parse_recipe_page() -> None:
    page = recipes.parse_recipe_page(f"{SITE}/gratin/?utm=x", recipe_html("gratin"))
    assert page is not None
    assert page.url == f"{SITE}/gratin/"
    assert page.slug == "gratin"
    assert page.title == "Recipe gratin"
    assert page.description == "Crispy tops & soft potatoes. It's great."  # no "Recipe video."
    assert page.image_url == f"{SITE}/img/gratin.jpg"
    assert page.author == "Nagi"
    assert page.published_at == datetime(2026, 11, 25, 16, tzinfo=UTC)
    assert (page.prep_min, page.cook_min, page.total_min) == (60, 155, 215)
    assert page.servings == "15 - 20 people"
    assert page.ingredient_tags == ["potato", "mozzarella"]  # salt is a staple
    assert page.courses == ["potato", "side dish"]
    assert page.cuisines == ["western"]
    assert page.categories == ["potato", "christmas sides"]
    assert (page.rating_value, page.rating_count, page.comment_count) == (4.9, 559, 1354)
    assert page.raw["recipeInstructions"]  # the full record is kept for the metadata JSON
    assert page.parsed()["published_at"] == "2026-11-25T16:00:00+00:00"


def test_pages_without_a_recipe() -> None:
    assert recipes.parse_recipe_page(f"{SITE}/party/", article_html("party")) is None
    assert recipes.parse_recipe_page(f"{SITE}/x/", "<html>not json <script>") is None
    broken = '<script type="application/ld+json">{not json</script>'
    assert recipes.parse_recipe_page(f"{SITE}/x/", broken) is None


def test_recipe_as_top_level_list_and_plain_values() -> None:
    body = (
        '<script type="application/ld+json">'
        + json.dumps(
            [
                {
                    "@type": ["Recipe"],
                    "name": "Soup",
                    "image": {"url": "/soup.jpg"},
                    "recipeIngredient": ["1 leek"],
                    "recipeCategory": "Main, Soup",
                    "author": "Someone",
                    "recipeYield": "4",
                }
            ]
        )
        + "</script>"
    )
    page = recipes.parse_recipe_page(f"{SITE}/soup", body)
    assert page is not None
    assert page.image_url == f"{SITE}/soup.jpg"
    assert page.courses == ["main", "soup"]
    assert page.author == "Someone"
    assert page.servings == "4"
    assert page.rating_count is None and page.comment_count is None


@pytest.mark.parametrize(
    ("value", "expected"),
    [("PT60M", 60), ("PT1H30M", 90), ("P0DT2H", 120), ("PT45S", 1), ("PT0M", None), ("x", None)],
)
def test_minutes(value: str, expected: int | None) -> None:
    assert recipes.minutes(value) == expected


def test_sitemaps_and_listing_links() -> None:
    children, pages = recipes.parse_sitemap(sitemap_index("post-sitemap.xml", "page-sitemap.xml"))
    assert children == [f"{SITE}/post-sitemap.xml", f"{SITE}/page-sitemap.xml"]
    assert pages == []
    _, pages = recipes.parse_sitemap(urlset(("a", "2026-01-01"), ("b", "2026-02-01")))
    assert [p.slug for p in pages] == ["a", "b"]
    assert recipes.parse_sitemap("<not xml") == ([], [])

    listing = (
        f'<a href="/beef-stroganoff/">x</a><a href="{SITE}/category/beef/">c</a>'
        '<a href="https://other.example/x/">o</a><a href="/beef-stroganoff/#comments">again</a>'
        '<a href="/wp-content/up.jpg">img</a><a href="/">home</a><a href="/pasta-bake">p</a>'
    )
    links = recipes.links_from_listing(f"{SITE}/recipes/", listing)
    assert [link.url for link in links] == [f"{SITE}/beef-stroganoff/", f"{SITE}/pasta-bake"]


def test_platform_for_host() -> None:
    assert recipes.platform_for_host("https://www.recipetineats.com/x/") == "recipetineats_com"


# --- jobs ----------------------------------------------------------------------------------


class FakeFetcher:
    def __init__(self, pages: dict[str, str], image: Path | None) -> None:
        self.pages = pages
        self.image = image
        self.fetched: list[str] = []
        self.fail: dict[str, DownloadError] = {}

    def text(self, url: str) -> str:
        self.fetched.append(url)
        if url in self.fail:
            raise self.fail[url]
        if url not in self.pages:
            raise DownloadError(f"HTTP Error 404: Not Found ({url})")
        return self.pages[url]

    def binary(self, url: str, max_bytes: int) -> bytes:
        self.fetched.append(url)
        if self.image is None:
            raise DownloadError("HTTP Error 404: Not Found")
        return self.image.read_bytes()


class FakeTastebud:
    def __init__(self) -> None:
        self.recipes: list[dict[str, Any]] = []
        self.metrics: list[dict[str, Any]] = []
        self.down = False

    def list_sources(self) -> list[dict[str, Any]]:
        return []

    def register_recipe(self, payload: dict[str, Any]) -> dict[str, Any]:
        if self.down:
            raise TastebudError("down")
        self.recipes.append(payload)
        return {"id": len(self.recipes), "created": True}

    def update_recipe_metrics(self, items: list[dict[str, Any]]) -> dict[str, Any]:
        self.metrics.extend(items)
        return {"updated": len(items), "missing": []}


def _site(*slugs: str, extra: dict[str, str] | None = None) -> dict[str, str]:
    pages = {
        f"{SITE}/sitemap_index.xml": sitemap_index("post-sitemap.xml", "page-sitemap.xml"),
        f"{SITE}/post-sitemap.xml": urlset(
            *[(s, f"2026-11-{10 + i:02d}") for i, s in enumerate(slugs)]
        ),
        f"{SITE}/page-sitemap.xml": urlset(("about", "2026-12-01")),
    }
    for slug in slugs:
        pages[f"{SITE}/{slug}/"] = (
            article_html(slug) if slug.startswith("party") else recipe_html(slug)
        )
    pages.update(extra or {})
    return pages


def _runner(factory, settings, fetcher, tastebud) -> jobs.JobRunner:
    return jobs.JobRunner(factory, settings, tastebud, fetcher_factory=lambda s, log: fetcher)


def _run(factory, runner, url=f"{SITE}/sitemap_index.xml", limit=None, platform="recipes") -> Job:
    with factory() as db:
        job = jobs.create_import_job(db, url, limit, MEDIA_RECIPE, platform)
    runner.run_job(job.id)
    with factory() as db:
        return db.get(Job, job.id)


def test_recipe_import_from_a_sitemap(factory, settings, png_image) -> None:
    fetcher = FakeFetcher(_site("gratin", "party-time", "soup"), png_image)
    tastebud = FakeTastebud()
    job = _run(factory, _runner(factory, settings, fetcher, tastebud))

    assert job.status == JOB_DONE, job.log
    assert job.media == MEDIA_RECIPE
    assert (job.found, job.new, job.skipped, job.failed) == (3, 2, 1, 0)
    assert "page-sitemap" not in " ".join(fetcher.fetched)  # pages sitemap skipped
    # Newest lastmod first.
    assert [r["external_id"] for r in tastebud.recipes] == ["soup", "gratin"]
    payload = tastebud.recipes[1]
    assert payload["platform"] == "recipes"
    assert payload["thumb_path"] == "thumbs/recipes/gratin.jpg"
    assert payload["creator"] == {"name": "Nagi"}
    assert payload["ingredient_tags"] == ["potato", "mozzarella"]
    assert payload["metrics"]["rating_count"] == 559
    media = settings.media_dir
    assert (media / "thumbs/recipes/gratin.jpg").read_bytes()[:2] == b"\xff\xd8"
    meta = json.loads((media / "metadata/recipes/gratin.json").read_text())
    assert meta["recipe"]["recipeInstructions"]
    assert meta["parsed"]["title"] == "Recipe gratin"
    assert meta["tastebud"]["job_id"] == job.id

    with factory() as db:
        rows = {d.external_id: d for d in db.scalars(select(Download))}
    assert rows["party-time"].status == DOWNLOAD_NOT_RECIPE
    assert rows["gratin"].status == DOWNLOAD_OK and rows["gratin"].registered
    assert all(d.media == MEDIA_RECIPE for d in rows.values())

    # A second run fetches only the sitemaps: everything is known (recipe or not).
    fetcher.fetched.clear()
    again = _run(factory, _runner(factory, settings, fetcher, tastebud))
    assert again.new == 0 and again.skipped == 3
    assert all("sitemap" in url for url in fetcher.fetched)


def test_limit_counts_pages_fetched(factory, settings, png_image) -> None:
    fetcher = FakeFetcher(_site("a", "b", "c"), png_image)
    tastebud = FakeTastebud()
    job = _run(factory, _runner(factory, settings, fetcher, tastebud), limit=2)
    assert job.new == 2
    assert [r["external_id"] for r in tastebud.recipes] == ["c", "b"]


def test_single_recipe_page_and_missing_photo(factory, settings) -> None:
    fetcher = FakeFetcher(_site("gratin"), image=None)
    tastebud = FakeTastebud()
    job = _run(factory, _runner(factory, settings, fetcher, tastebud), url=f"{SITE}/gratin/")
    assert job.status == JOB_DONE, job.log
    assert job.new == 1
    assert tastebud.recipes[0]["thumb_path"] is None
    assert "No photo" in job.log


def test_platform_from_the_host_when_unknown(factory, settings, png_image) -> None:
    fetcher = FakeFetcher(_site("gratin"), png_image)
    tastebud = FakeTastebud()
    _run(factory, _runner(factory, settings, fetcher, tastebud), platform=None)
    assert tastebud.recipes[0]["platform"] == "example_recipes_com"


def test_unregistered_recipes_are_sent_later(factory, settings, png_image) -> None:
    fetcher = FakeFetcher(_site("gratin"), png_image)
    tastebud = FakeTastebud()
    tastebud.down = True
    job = _run(factory, _runner(factory, settings, fetcher, tastebud))
    assert "will retry" in job.log
    tastebud.down = False
    _run(factory, _runner(factory, settings, fetcher, tastebud))
    assert [r["external_id"] for r in tastebud.recipes] == ["gratin"]
    assert tastebud.recipes[0]["metrics"]["rating_count"] == 559
    with factory() as db:
        assert db.scalars(select(Download)).one().registered


def test_rate_limit_stops_the_job(factory, settings, png_image) -> None:
    fetcher = FakeFetcher(_site("a", "b"), png_image)
    fetcher.fail[f"{SITE}/b/"] = DownloadError("HTTP Error 429: Too Many Requests")
    tastebud = FakeTastebud()
    job = _run(factory, _runner(factory, settings, fetcher, tastebud))
    assert job.status == JOB_FAILED
    assert f"{SITE}/a/" not in fetcher.fetched  # stopped at b (newest first)


def test_recipe_watch_imports_everything_then_refreshes(factory, settings, png_image) -> None:
    fetcher = FakeFetcher(_site("a", "b"), png_image)
    tastebud = FakeTastebud()
    runner = _runner(factory, settings, fetcher, tastebud)
    with factory() as db:
        watch = watches.create_watch(
            db,
            kind="url",
            url=f"{SITE}/sitemap_index.xml",
            platform="recipes",
            media=MEDIA_RECIPE,
        )
        job = watches.create_watch_job(db, watch, settings)
        assert (job.media, job.platform, job.max_items) == (MEDIA_RECIPE, "recipes", None)
    runner.run_job(job.id)
    with factory() as db:
        assert db.get(Watch, watch.id).initial_done
        assert db.get(Job, job.id).new == 2

    # The next check re-reads young recipes for fresh ratings.
    fetcher.pages[f"{SITE}/a/"] = recipe_html(
        "a", aggregateRating={"ratingValue": "5", "ratingCount": "600"}
    )
    with factory() as db:
        job = watches.create_watch_job(db, db.get(Watch, watch.id), settings)
    runner.run_job(job.id)
    fresh = {m["external_id"]: m for m in tastebud.metrics}
    assert fresh["a"]["rating_count"] == 600
    with factory() as db:
        assert db.get(Job, job.id).metrics_updated == 2
    meta = json.loads((settings.media_dir / "metadata/recipes/a.json").read_text())
    assert meta["parsed"]["rating_count"] == 600
    assert len(meta["tastebud"]["metrics_refreshed_at"]) == 1


def test_import_api_takes_media(client, auth) -> None:
    class NoRunner:
        def submit(self, job_id: int) -> None:
            pass

        def stop(self) -> None:
            pass

    client.app.state.runner = NoRunner()
    body = {"url": f"{SITE}/sitemap_index.xml", "media": "recipe", "platform": "recipes"}
    made = client.post("/api/import", json=body, headers=auth)
    assert made.status_code == 202, made.text
    assert made.json()["media"] == "recipe"
    bad = client.post("/api/import", json={**body, "platform": "Bad Key"}, headers=auth)
    assert bad.status_code == 422
    watch = client.post(
        "/api/watches",
        json={"kind": "url", "url": f"{SITE}/sitemap_index.xml", "media": "recipe"},
        headers=auth,
    )
    assert watch.json()["media"] == "recipe"


def test_real_fetcher_waits_between_requests(settings) -> None:
    from dataclasses import replace

    waits: list[float] = []
    now = [100.0]
    fetcher = recipes.YtDlpFetcher(
        replace(settings, recipe_sleep=3.0),
        lambda line: None,
        sleep=waits.append,
        clock=lambda: now[0],
    )
    fetcher._pause()
    assert waits == []
    now[0] += 1.0
    fetcher._pause()
    assert len(waits) == 1 and 2.0 <= waits[0] <= 3.5


def test_author_by_reference_total_from_parts_and_video_note() -> None:
    """As RecipeTin Eats' Yoast graph has it: the author is a reference to a Person node."""
    person = "https://www.example-recipes.com/#/schema/person/1"
    page = recipe_html(
        "men",
        author={"@id": person},
        totalTime=None,
        prepTime="PT30M",
        cookTime="PT40M",
        description="Recipe video above. Classic gingerbread men!",
    )
    node = json.dumps({"@type": "Person", "@id": person, "name": "Nagi | RecipeTin Eats"})
    page = page.replace('{"@type": "WebPage"', f'{node}, {{"@type": "WebPage"')
    parsed = recipes.parse_recipe_page(f"{SITE}/men/", page)
    assert parsed is not None
    assert parsed.author == "Nagi"
    assert parsed.total_min == 70
    assert parsed.description == "Classic gingerbread men!"


@pytest.mark.parametrize(
    ("line", "expected"),
    [
        ("250g/ 8 oz cream cheese (, softened)", "250g/ 8 oz cream cheese (softened)"),
        ("2 tbsp honey ((or maple syrup))", "2 tbsp honey (or maple syrup)"),
        ("1 cup flour", "1 cup flour"),
    ],
)
def test_tidy_ingredient(line: str, expected: str) -> None:
    assert recipes.tidy_ingredient(line) == expected
