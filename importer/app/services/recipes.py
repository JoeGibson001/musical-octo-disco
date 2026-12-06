"""Recipe pages: find them (sitemaps or listing pages) and read their schema.org Recipe data.

Most recipe sites embed a schema.org `Recipe` as JSON-LD for search engines, so one
parser covers them all: no per-site scraping of the page layout. The `Article` node
next to it (Yoast) adds the site's categories and the comment count.

Pages are fetched through yt-dlp's networking (services/downloader settings), so the
proxy, the network guard and DNS over HTTPS apply exactly as for videos, with a pause
between requests so a whole catalogue is fetched gently.
"""

from __future__ import annotations

import contextlib
import html
import json
import random
import re
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from html.parser import HTMLParser
from typing import Any, Protocol
from urllib.parse import urljoin, urlsplit, urlunsplit
from xml.etree import ElementTree

from app.config import Settings
from app.services import ingredients
from app.services.downloader import DownloadError, LogFn, YtDlpDownloader

MAX_PAGE_BYTES = 8 * 1024 * 1024
MAX_IMAGE_BYTES = 20 * 1024 * 1024
MAX_SITEMAPS = 50
MAX_INGREDIENT_LINES = 100
MAX_CATEGORIES = 8
USER_AGENT = "Mozilla/5.0 (compatible; Tastebud/{version}; personal recipe feed)"

_SLUG_RE = re.compile(r"[^a-z0-9_-]+")
_DURATION_RE = re.compile(
    r"^P(?:(?P<d>\d+(?:\.\d+)?)D)?(?:T(?:(?P<h>\d+(?:\.\d+)?)H)?"
    r"(?:(?P<m>\d+(?:\.\d+)?)M)?(?:(?P<s>\d+(?:\.\d+)?)S)?)?$",
    re.IGNORECASE,
)
_VIDEO_PREFIX = re.compile(r"^\s*(recipe\s+)?video(\s+(above|below))?\.\s*", re.IGNORECASE)


# --- finding recipe pages -------------------------------------------------------------


@dataclass
class PageEntry:
    """A page that may be a recipe."""

    url: str
    slug: str
    lastmod: datetime | None = None


def slug_of(url: str) -> str:
    """The page's id within its site: the URL path, e.g. 'beef-stroganoff'."""
    path = urlsplit(url).path.strip("/").lower()
    slug = _SLUG_RE.sub("-", path.replace("/", "--")).strip("-")
    return slug[:200] or "home"


def canonical_url(url: str) -> str:
    """https, no query or fragment, with the path's trailing slash kept as the site has it."""
    parts = urlsplit(url.strip())
    return urlunsplit((parts.scheme or "https", parts.netloc.lower(), parts.path or "/", "", ""))


def _parse_date(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip().replace("Z", "+00:00")
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        try:
            parsed = datetime.strptime(text[:10], "%Y-%m-%d")
        except ValueError:
            return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def looks_like_sitemap(url: str, body: str) -> bool:
    head = body.lstrip()[:500].lower()
    return url.lower().endswith(".xml") or "<urlset" in head or "<sitemapindex" in head


def parse_sitemap(xml: str) -> tuple[list[str], list[PageEntry]]:
    """(child sitemaps, pages) from a sitemap or sitemap index. Bad XML gives nothing."""
    try:
        root = ElementTree.fromstring(xml.encode("utf-8") if isinstance(xml, str) else xml)
    except ElementTree.ParseError:
        return [], []
    children: list[str] = []
    pages: list[PageEntry] = []
    for node in root:
        tag = node.tag.rsplit("}", 1)[-1]
        loc = lastmod = None
        for child in node:
            name = child.tag.rsplit("}", 1)[-1]
            if name == "loc" and child.text:
                loc = child.text.strip()
            elif name == "lastmod" and child.text:
                lastmod = _parse_date(child.text)
        if not loc or not loc.startswith(("http://", "https://")):
            continue
        if tag == "sitemap":
            children.append(loc)
        elif tag == "url":
            pages.append(PageEntry(url=canonical_url(loc), slug=slug_of(loc), lastmod=lastmod))
    return children, pages


def _wanted_sitemap(url: str) -> bool:
    """Post sitemaps hold the recipes; skip pages, categories, tags, authors and images."""
    name = urlsplit(url).path.rsplit("/", 1)[-1].lower()
    unwanted = ("page-", "category", "tag-", "post_tag", "author", "image", "video", "attachment")
    return not any(word in name for word in unwanted)


class _LinkParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.links: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "a":
            href = dict(attrs).get("href")
            if href:
                self.links.append(href)


_NOT_RECIPE_PATHS = re.compile(
    r"^/(category|tag|author|page|wp-|feed|search|about|contact|privacy|terms|shop|"
    r"cart|account|login|subscribe|newsletter|recipes/?$)",
    re.IGNORECASE,
)


def links_from_listing(page_url: str, body: str) -> list[PageEntry]:
    """Same-site links on an HTML page that could be recipes (in page order, no repeats)."""
    parser = _LinkParser()
    parser.feed(body)
    host = (urlsplit(page_url).hostname or "").lower()
    seen: dict[str, PageEntry] = {}
    for href in parser.links:
        absolute = urljoin(page_url, href)
        parts = urlsplit(absolute)
        if parts.scheme not in ("http", "https") or (parts.hostname or "").lower() != host:
            continue
        path = parts.path or "/"
        if path == "/" or _NOT_RECIPE_PATHS.match(path) or "." in path.rsplit("/", 1)[-1]:
            continue
        url = canonical_url(absolute)
        if url != canonical_url(page_url):
            seen.setdefault(url, PageEntry(url=url, slug=slug_of(url)))
    return list(seen.values())


# --- reading a recipe page ---------------------------------------------------------------


class _PageParser(HTMLParser):
    """JSON-LD blocks and a few meta tags."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.json_ld: list[str] = []
        self.meta: dict[str, str] = {}
        self.canonical: str | None = None
        self._in_json = False
        self._buffer: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = {k.lower(): (v or "") for k, v in attrs}
        if tag == "script" and values.get("type", "").lower() == "application/ld+json":
            self._in_json = True
            self._buffer = []
        elif tag == "meta":
            key = values.get("property") or values.get("name")
            if key and "content" in values:
                self.meta.setdefault(key.lower(), values["content"])
        elif tag == "link" and values.get("rel", "").lower() == "canonical" and values.get("href"):
            self.canonical = values["href"]

    def handle_data(self, data: str) -> None:
        if self._in_json:
            self._buffer.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag == "script" and self._in_json:
            self._in_json = False
            self.json_ld.append("".join(self._buffer))


def _types(node: dict[str, Any]) -> set[str]:
    raw = node.get("@type")
    values = raw if isinstance(raw, list) else [raw]
    return {str(v).rsplit("/", 1)[-1] for v in values if v}


def _nodes(data: Any) -> Iterable[dict[str, Any]]:
    """Every object in a JSON-LD document: top level, lists and @graph."""
    if isinstance(data, list):
        for item in data:
            yield from _nodes(item)
    elif isinstance(data, dict):
        yield data
        if isinstance(data.get("@graph"), list):
            yield from _nodes(data["@graph"])


def _text(value: Any) -> str:
    """A clean single string: entities decoded, tags and extra spaces removed."""
    if isinstance(value, list):
        value = value[0] if value else ""
    if isinstance(value, dict):
        value = value.get("name") or value.get("text") or ""
    text = html.unescape(str(value or ""))
    text = re.sub(r"<[^>]+>", " ", text)
    return " ".join(text.split())


def _texts(value: Any) -> list[str]:
    items = value if isinstance(value, list) else [value]
    out: dict[str, None] = {}
    for item in items:
        if isinstance(item, str):
            parts = item.split(",") if "," in item and len(item) < 200 else [item]
        else:
            parts = [_text(item)]
        for part in parts:
            clean = _text(part)
            if clean:
                out.setdefault(clean, None)
    return list(out)


def minutes(value: Any) -> int | None:
    """ISO 8601 duration ("PT1H30M") to whole minutes."""
    if not isinstance(value, str):
        return None
    match = _DURATION_RE.match(value.strip())
    if not match or not any(match.groupdict().values()):
        return None
    total = sum(
        float(match.group(key) or 0) * factor
        for key, factor in (("d", 1440), ("h", 60), ("m", 1), ("s", 1 / 60))
    )
    return round(total) if total > 0 else None


def _image_url(value: Any, page_url: str) -> str | None:
    """The first (usually largest) image."""
    if isinstance(value, list):
        for item in value:
            found = _image_url(item, page_url)
            if found:
                return found
        return None
    if isinstance(value, dict):
        return _image_url(value.get("url") or value.get("contentUrl"), page_url)
    if isinstance(value, str) and value.strip():
        url = urljoin(page_url, value.strip())
        return url if url.startswith(("http://", "https://")) else None
    return None


def _number(value: Any) -> float | None:
    try:
        number = float(str(value).replace(",", ""))
    except (TypeError, ValueError):
        return None
    return number if number >= 0 else None


def _servings(value: Any) -> str | None:
    """recipeYield is often ["15", "15 - 20 people"]: prefer the one with words."""
    options = [_text(v) for v in (value if isinstance(value, list) else [value])]
    options = [o for o in options if o]
    if not options:
        return None
    worded = [o for o in options if re.search(r"[a-z]", o, re.IGNORECASE)]
    return (worded or options)[0][:100]


def _category(name: str) -> str:
    """'Potato Recipes' -> 'potato', 'Christmas Sides: Warm &amp; Hearty' -> 'christmas sides'."""
    text = html.unescape(name).lower().split(":", 1)[0]
    text = re.sub(r"\brecipes?\b", " ", text)
    return " ".join(text.split()).strip(" -&")[:100]


def _video(value: Any) -> str | None:
    if isinstance(value, list):
        value = value[0] if value else None
    if isinstance(value, dict):
        for key in ("contentUrl", "embedUrl", "url"):
            url = value.get(key)
            if isinstance(url, str) and url.startswith(("http://", "https://")):
                return url
    return None


@dataclass
class RecipePage:
    """What the importer keeps from one recipe page."""

    url: str
    slug: str
    title: str
    description: str
    image_url: str | None
    author: str | None
    published_at: datetime | None
    modified_at: datetime | None
    prep_min: int | None
    cook_min: int | None
    total_min: int | None
    servings: str | None
    ingredients: list[str]
    ingredient_tags: list[str]
    courses: list[str]
    cuisines: list[str]
    categories: list[str]
    rating_value: float | None
    rating_count: int | None
    comment_count: int | None
    video_url: str | None
    raw: dict[str, Any] = field(default_factory=dict)  # the Recipe node, as published
    article: dict[str, Any] = field(default_factory=dict)

    def metrics(self) -> dict[str, float | int | None]:
        return {
            "rating_value": self.rating_value,
            "rating_count": self.rating_count,
            "comment_count": self.comment_count,
        }

    def parsed(self) -> dict[str, Any]:
        """The parsed fields, for the metadata JSON."""
        return {
            "url": self.url,
            "slug": self.slug,
            "title": self.title,
            "description": self.description,
            "image_url": self.image_url,
            "author": self.author,
            "published_at": self.published_at.isoformat() if self.published_at else None,
            "modified_at": self.modified_at.isoformat() if self.modified_at else None,
            "prep_min": self.prep_min,
            "cook_min": self.cook_min,
            "total_min": self.total_min,
            "servings": self.servings,
            "ingredients": self.ingredients,
            "ingredient_tags": self.ingredient_tags,
            "courses": self.courses,
            "cuisines": self.cuisines,
            "categories": self.categories,
            "video_url": self.video_url,
            **self.metrics(),
        }


def tidy_ingredient(line: str) -> str:
    """WP Recipe Maker notes: "cheese (, soft)" -> "cheese (soft)", "((or x))" -> "(or x)"."""
    line = re.sub(r"\(\s*,\s*", "(", line)
    line = re.sub(r"\(\(([^()]*)\)\)", r"(\1)", line)
    line = re.sub(r"\s+\)", ")", line)
    return " ".join(line.split())


def _total(recipe: dict[str, Any]) -> int | None:
    """totalTime, or prep + cook when the site leaves it out."""
    total = minutes(recipe.get("totalTime"))
    if total is not None:
        return total
    parts = [minutes(recipe.get(key)) for key in ("prepTime", "cookTime")]
    known = [p for p in parts if p is not None]
    return sum(known) if known else None


def _author(value: Any, by_id: dict[str, dict[str, Any]]) -> str | None:
    """The author's name. Yoast graphs point at a Person node by @id; "Nagi | Site" -> "Nagi"."""
    if isinstance(value, list):
        value = value[0] if value else None
    if isinstance(value, dict) and not value.get("name") and value.get("@id") in by_id:
        value = by_id[value["@id"]]
    name = _text(value).split(" | ", 1)[0].strip()
    return name[:255] or None


def parse_recipe_page(page_url: str, body: str) -> RecipePage | None:
    """The recipe on a page, or None if it has no schema.org Recipe (not a recipe)."""
    parser = _PageParser()
    with contextlib.suppress(Exception):  # malformed HTML: use what was read
        parser.feed(body)
    nodes: list[dict[str, Any]] = []
    for block in parser.json_ld:
        try:
            nodes.extend(_nodes(json.loads(block)))
        except ValueError:
            continue
    recipe = next((n for n in nodes if "Recipe" in _types(n)), None)
    if recipe is None:
        return None
    by_id = {n["@id"]: n for n in nodes if isinstance(n.get("@id"), str)}
    article = next((n for n in nodes if _types(n) & {"Article", "BlogPosting", "NewsArticle"}), {})
    url = canonical_url(parser.canonical or page_url)
    lines = [
        tidy_ingredient(_text(line))
        for line in recipe.get("recipeIngredient") or recipe.get("ingredients") or []
    ]
    lines = [line for line in lines if line][:MAX_INGREDIENT_LINES]
    rating = (
        recipe.get("aggregateRating") if isinstance(recipe.get("aggregateRating"), dict) else {}
    )
    rating_count = _number(rating.get("ratingCount") or rating.get("reviewCount"))
    comments = _number(article.get("commentCount") if article else None)
    description = _VIDEO_PREFIX.sub("", _text(recipe.get("description")))
    if not description:
        description = _text(parser.meta.get("og:description") or parser.meta.get("description"))
    sections = article.get("articleSection") if article else None
    categories = [c for c in (_category(s) for s in _texts(sections)) if c][:MAX_CATEGORIES]
    return RecipePage(
        url=url,
        slug=slug_of(url),
        title=_text(recipe.get("name")) or _text(parser.meta.get("og:title")) or slug_of(url),
        description=description[:5000],
        image_url=_image_url(recipe.get("image"), url)
        or _image_url(parser.meta.get("og:image"), url),
        author=_author(recipe.get("author"), by_id),
        published_at=_parse_date(recipe.get("datePublished") or article.get("datePublished")),
        modified_at=_parse_date(recipe.get("dateModified") or article.get("dateModified")),
        prep_min=minutes(recipe.get("prepTime")),
        cook_min=minutes(recipe.get("cookTime")),
        total_min=_total(recipe),
        servings=_servings(recipe.get("recipeYield")),
        ingredients=lines,
        ingredient_tags=ingredients.ingredient_tags(lines),
        courses=[c.lower()[:100] for c in _texts(recipe.get("recipeCategory"))][:5],
        cuisines=[c.lower()[:100] for c in _texts(recipe.get("recipeCuisine"))][:5],
        categories=list(dict.fromkeys(categories)),
        rating_value=_number(rating.get("ratingValue")),
        rating_count=int(rating_count) if rating_count is not None else None,
        comment_count=int(comments) if comments is not None else None,
        video_url=_video(recipe.get("video")),
        raw=recipe,
        article={k: article.get(k) for k in ("articleSection", "commentCount", "wordCount")}
        if article
        else {},
    )


# --- fetching ------------------------------------------------------------------------------


class PageFetcher(Protocol):
    def text(self, url: str) -> str: ...

    def binary(self, url: str, max_bytes: int) -> bytes: ...


class YtDlpFetcher:
    """Fetches pages through yt-dlp's networking (proxy, cookies-free, network guard).

    Waits `recipe_sleep` seconds (plus up to half again at random) between requests.
    """

    def __init__(
        self,
        settings: Settings,
        log: LogFn,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.settings = settings
        self.log = log
        self._sleep = sleep
        self._clock = clock
        self._last: float | None = None
        self._ydl: Any = None

    def _client(self) -> Any:
        if self._ydl is None:
            import yt_dlp

            opts = YtDlpDownloader(self.settings, self.log)._base_opts()
            opts["http_headers"] = {
                "User-Agent": USER_AGENT.format(version=self.settings.version),
                "Accept-Language": "en-AU,en;q=0.8",
            }
            self._ydl = yt_dlp.YoutubeDL(opts)
        return self._ydl

    def _pause(self) -> None:
        gap = max(0.0, self.settings.recipe_sleep)
        if self._last is not None and gap:
            wait = gap * random.uniform(1.0, 1.5) - (self._clock() - self._last)
            if wait > 0:
                self._sleep(wait)
        self._last = self._clock()

    def _get(self, url: str, max_bytes: int) -> bytes:
        from yt_dlp.networking import Request
        from yt_dlp.networking.exceptions import HTTPError, RequestError

        self._pause()
        try:
            with self._client().urlopen(Request(url)) as response:
                data = response.read(max_bytes + 1)
        except HTTPError as exc:
            raise DownloadError(f"HTTP Error {exc.status}: {exc.reason} ({url})") from exc
        except RequestError as exc:
            raise DownloadError(f"Could not fetch {url}: {exc}") from exc
        if len(data) > max_bytes:
            raise DownloadError(f"{url} is too big.")
        return data

    def text(self, url: str) -> str:
        return self._get(url, MAX_PAGE_BYTES).decode("utf-8", errors="replace")

    def binary(self, url: str, max_bytes: int) -> bytes:
        return self._get(url, max_bytes)

    def close(self) -> None:
        if self._ydl is not None:
            self._ydl.close()
            self._ydl = None


def list_pages(fetcher: PageFetcher, url: str, log: LogFn) -> tuple[bool, list[PageEntry]]:
    """(is_single_page, pages) for a sitemap, sitemap index, listing page or one recipe page.

    Sitemaps are read in full (newest lastmod first). An HTML page that is itself a
    recipe is returned on its own; any other HTML page gives its same-site links.
    """
    body = fetcher.text(url)
    if looks_like_sitemap(url, body):
        pages: dict[str, PageEntry] = {}
        queue = [url]
        seen: set[str] = set()
        first = True
        while queue and len(seen) < MAX_SITEMAPS:
            current = queue.pop(0)
            if current in seen:
                continue
            seen.add(current)
            text = body if first else fetcher.text(current)
            first = False
            children, entries = parse_sitemap(text)
            queue.extend(c for c in children if _wanted_sitemap(c))
            for entry in entries:
                pages.setdefault(entry.url, entry)
        oldest = datetime.min.replace(tzinfo=UTC)
        ordered = sorted(pages.values(), key=lambda p: p.lastmod or oldest, reverse=True)
        log(f"Read {len(seen)} sitemap(s).")
        return False, ordered
    if parse_recipe_page(url, body) is not None:
        canonical = canonical_url(url)
        return True, [PageEntry(url=canonical, slug=slug_of(canonical))]
    return False, links_from_listing(url, body)


def platform_for_host(url: str) -> str:
    """A platform key for a recipe site without a tastebud source: 'recipetineats_com'."""
    host = (urlsplit(url).hostname or "unknown").lower()
    for prefix in ("www.", "m."):
        if host.startswith(prefix):
            host = host[len(prefix) :]
    return re.sub(r"[^a-z0-9_]", "_", host)[:64] or "unknown"
