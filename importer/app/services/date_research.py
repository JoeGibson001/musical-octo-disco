"""Date idea research with the Claude API and web search (CLAUDE.md section 22).

Claude looks up real places and events for an area (and dates, for a trip) and hands
back the ideas by calling the save_date_ideas tool. Runs inside an importer job, so it
goes through the proxy like everything else. The API key (ANTHROPIC_API_KEY) is set by
Joe in .env and never logged.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from app.config import Settings
from app.services import claude_budget
from app.services.downloader import LogFn

SAVE_TOOL = "save_date_ideas"
MAX_TURNS = 12
PRICES = ("free", "$", "$$", "$$$")
CATEGORIES = (
    "food",
    "drinks",
    "outdoors",
    "culture",
    "entertainment",
    "active",
    "relaxing",
    "event",
    "at home",
    "other",
)

SYSTEM = """You research date ideas for couples using Tastebud, an app where partners \
swipe on ideas and see the ones they both like.

Use web search to find real, current places and things to do in or near the place given. \
Mix it up: food and drink, outdoors, culture, entertainment, active, relaxing, cheap and \
fancy, day and night, plus a few events with dates when you can find them. Prefer \
specific, well reviewed places that are open now, and check details on their own sites \
when you can. Don't include anything that has closed or that you can't confirm exists. \
Write in Australian English. Titles are short and inviting (under 60 characters); \
descriptions say in two or three sentences what you'd do and why it makes a good date.

When you're done, call the save_date_ideas tool once with all the ideas. Don't write \
the ideas out as text."""


def tool_schema() -> dict[str, Any]:
    nullable = {"type": ["string", "null"]}
    idea = {
        "type": "object",
        "additionalProperties": False,
        "required": [
            "title",
            "description",
            "category",
            "price",
            "when",
            "where",
            "address",
            "url",
            "image_url",
            "starts_on",
            "ends_on",
            "tags",
            "appeal",
        ],
        "properties": {
            "title": {"type": "string", "description": "Short and inviting, under 60 chars."},
            "description": {"type": "string", "description": "Two or three sentences."},
            "category": {"type": "string", "enum": list(CATEGORIES)},
            "price": {"type": "string", "enum": list(PRICES)},
            "when": {
                "type": "string",
                "description": "Best time, e.g. 'Sunday mornings', 'Evenings', 'Any time'.",
            },
            "where": {"type": "string", "description": "Venue name and suburb or town."},
            "address": nullable | {"description": "Street address, if there is one."},
            "url": nullable | {"description": "The venue's or event's own page."},
            "image_url": nullable | {"description": "A photo of it (direct image link)."},
            "starts_on": nullable | {"description": "Events only: first day, YYYY-MM-DD."},
            "ends_on": nullable | {"description": "Events only: last day, YYYY-MM-DD."},
            "tags": {
                "type": "array",
                "items": {"type": "string"},
                "description": "Two to five short lowercase tags, e.g. 'italian', 'beach'.",
            },
            "appeal": {
                "type": "integer",
                "description": "How good a date this is, 1 to 10.",
            },
        },
    }
    return {
        "name": SAVE_TOOL,
        "description": "Save the researched date ideas. Call once, with every idea.",
        "strict": True,
        "eager_input_streaming": True,
        "input_schema": {
            "type": "object",
            "additionalProperties": False,
            "required": ["ideas"],
            "properties": {"ideas": {"type": "array", "items": idea}},
        },
    }


def prompt(params: dict[str, Any]) -> str:
    place = params["place"]
    count = int(params.get("count") or 20)
    lines = [f"Find {count} date ideas in or near {place}."]
    if params.get("starts_on") and params.get("ends_on"):
        lines.append(
            f"The couple will be visiting from {params['starts_on']} to {params['ends_on']}: "
            "favour things worth travelling for, and include events on during those dates."
        )
    else:
        lines.append("They live there. Include a few events coming up in the next six weeks.")
    if params.get("today"):
        lines.append(f"Today is {params['today']}.")
    avoid = [a for a in params.get("avoid") or [] if isinstance(a, str)][:300]
    if avoid:
        lines.append("They already have these ideas, so find different ones:")
        lines.extend(f"- {a}" for a in avoid)
    return "\n".join(lines)


class ResearchError(RuntimeError):
    """A run that went wrong; `cost` is what it had spent by then (US$)."""

    cost: float = 0.0


_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_URL = re.compile(r"^https?://\S+$")


def _text(value: Any, limit: int) -> str:
    return " ".join(str(value).split())[:limit] if isinstance(value, str) else ""


def clean_ideas(raw: Any) -> list[dict[str, Any]]:
    """Validate what Claude sent (streamed tool input is checked here, not trusted)."""
    if not isinstance(raw, dict) or not isinstance(raw.get("ideas"), list):
        raise ResearchError("Claude's answer had no list of ideas.")
    out = []
    seen: set[str] = set()
    for item in raw["ideas"]:
        if not isinstance(item, dict):
            continue
        title = _text(item.get("title"), 120)
        if len(title) < 3 or title.lower() in seen:
            continue
        seen.add(title.lower())

        def maybe(key: str, pattern: re.Pattern[str], item: dict[str, Any] = item) -> str | None:
            value = item.get(key)
            return value if isinstance(value, str) and pattern.match(value) else None

        appeal = item.get("appeal")
        tags = [_text(t, 40).lower() for t in item.get("tags") or [] if isinstance(t, str)]
        out.append(
            {
                "title": title,
                "description": _text(item.get("description"), 1200),
                "category": item.get("category") if item.get("category") in CATEGORIES else "other",
                "price": item.get("price") if item.get("price") in PRICES else None,
                "when": _text(item.get("when"), 80),
                "where": _text(item.get("where"), 160),
                "address": _text(item.get("address"), 200) or None,
                "url": maybe("url", _URL),
                "image_url": maybe("image_url", _URL),
                "starts_on": maybe("starts_on", _DATE),
                "ends_on": maybe("ends_on", _DATE) or maybe("starts_on", _DATE),
                "tags": [t for t in tags if t][:5],
                "appeal": max(1, min(10, appeal)) if isinstance(appeal, int) else 5,
            }
        )
    return out


def idea_id(area_key: str, title: str) -> str:
    digest = hashlib.sha1(f"{area_key}|{title.lower()}".encode()).hexdigest()[:16]
    slug = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")[:40]
    return f"{slug}-{digest}" if slug else digest


def idea_payload(
    idea: dict[str, Any],
    *,
    platform: str,
    area_key: str,
    thumb_path: str | None,
    metadata_path: str,
) -> dict[str, Any]:
    info = {
        "category": idea["category"],
        "price": idea["price"],
        "when": idea["when"],
        "where": idea["where"],
        "address": idea["address"],
        "appeal": idea["appeal"],
    }
    return {
        "platform": platform,
        "external_id": idea_id(area_key, idea["title"]),
        "kind": "date",
        "title": idea["title"],
        "subtitle": idea["where"],
        "description": idea["description"],
        "url": idea["url"] or "",
        "thumb_path": thumb_path,
        "metadata_path": metadata_path,
        "info": {k: v for k, v in info.items() if v not in (None, "")},
        "tags": [idea["category"], *idea["tags"]],
        "rating": None,
        "area_key": area_key,
        "starts_on": idea["starts_on"],
        "ends_on": idea["ends_on"],
    }


@dataclass
class ResearchResult:
    ideas: list[dict[str, Any]]
    searches: int
    input_tokens: int
    output_tokens: int
    cost: float = 0.0


Researcher = Callable[[dict[str, Any], LogFn], ResearchResult]


def claude_researcher(settings: Settings) -> Researcher:
    """The real thing: Claude (settings.claude_model) with web search and web fetch."""

    def run(params: dict[str, Any], write_log: LogFn) -> ResearchResult:
        if not settings.anthropic_api_key:
            raise ResearchError(
                "No Claude API key: set ANTHROPIC_API_KEY in the .env file and restart."
            )
        import anthropic
        from anthropic import Anthropic, DefaultHttpxClient

        client = Anthropic(
            api_key=settings.anthropic_api_key,
            http_client=DefaultHttpxClient(proxy=settings.proxy_url or None, trust_env=False),
            max_retries=3,
            timeout=900,
        )
        tools: list[Any] = [
            {"type": "web_search_20260318", "name": "web_search", "max_uses": 20},
            {"type": "web_fetch_20260318", "name": "web_fetch", "max_uses": 15},
            tool_schema(),
        ]
        messages: list[Any] = [{"role": "user", "content": prompt(params)}]
        searches = input_tokens = output_tokens = cache_write = cache_read = 0

        def spent() -> float:
            return claude_budget.cost_of(
                settings.claude_model,
                input_tokens=input_tokens,
                output_tokens=output_tokens,
                cache_write=cache_write,
                cache_read=cache_read,
                searches=searches,
            )

        def fail(message: str) -> ResearchError:
            error = ResearchError(message)
            error.cost = spent()
            return error

        nudged = False
        try:
            for _turn in range(MAX_TURNS):
                with client.beta.messages.stream(
                    model=settings.claude_model,
                    max_tokens=32000,
                    system=SYSTEM,
                    thinking={"type": "adaptive"},
                    output_config={"effort": "medium"},
                    tools=tools,
                    messages=messages,
                    betas=["server-side-fallback-2026-07-01"],
                    fallbacks="default",
                ) as stream:
                    message = stream.get_final_message()
                usage = message.usage
                input_tokens += getattr(usage, "input_tokens", 0) or 0
                output_tokens += getattr(usage, "output_tokens", 0) or 0
                cache_write += getattr(usage, "cache_creation_input_tokens", 0) or 0
                cache_read += getattr(usage, "cache_read_input_tokens", 0) or 0
                server = getattr(usage, "server_tool_use", None)
                searches += getattr(server, "web_search_requests", 0) or 0 if server else 0
                if message.stop_reason == "refusal":
                    raise ResearchError("Claude declined this research request.")
                if message.stop_reason == "max_tokens":
                    raise ResearchError("Claude ran out of room before saving the ideas.")
                saved = next(
                    (
                        b
                        for b in message.content
                        if b.type == "tool_use" and getattr(b, "name", "") == SAVE_TOOL
                    ),
                    None,
                )
                if saved is not None:
                    ideas = clean_ideas(saved.input)
                    write_log(
                        f"Claude found {len(ideas)} idea(s) with {searches} web search(es); "
                        f"{input_tokens} input and {output_tokens} output tokens, "
                        f"about US${spent():.2f}."
                    )
                    return ResearchResult(ideas, searches, input_tokens, output_tokens, spent())
                messages.append({"role": "assistant", "content": message.content})
                if message.stop_reason == "pause_turn":
                    write_log("Claude is still researching...")
                    continue
                if nudged:
                    break
                nudged = True
                messages.append(
                    {
                        "role": "user",
                        "content": "Now call save_date_ideas with every idea you found.",
                    }
                )
        except ResearchError as exc:
            exc.cost = spent()
            raise
        except anthropic.AuthenticationError:
            raise fail("The Claude API key was refused (check ANTHROPIC_API_KEY).") from None
        except anthropic.PermissionDeniedError:
            raise fail("The Claude API key can't use this model or web search.") from None
        except anthropic.RateLimitError:
            raise fail("The Claude API is rate limiting us; try again later.") from None
        except anthropic.APIConnectionError as exc:
            raise fail(f"Could not reach the Claude API: {type(exc).__name__}") from None
        except anthropic.APIStatusError as exc:
            raise fail(f"Claude API error {exc.status_code}: {exc.message[:300]}") from None
        raise fail("Claude finished without saving any ideas.")

    return run
