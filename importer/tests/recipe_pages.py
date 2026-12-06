"""Sample recipe-site pages for tests (shaped like RecipeTin Eats: WP Recipe Maker + Yoast)."""

from __future__ import annotations

import json
from typing import Any

SITE = "https://www.example-recipes.com"


def recipe_html(slug: str, **overrides: Any) -> str:
    recipe: dict[str, Any] = {
        "@type": "Recipe",
        "name": f"Recipe {slug}",
        "author": {"@type": "Person", "name": "Nagi"},
        "description": "Recipe video. Crispy tops &amp; soft potatoes. It&#39;s great.",
        "datePublished": "2026-11-25T16:00:00+00:00",
        "image": [f"{SITE}/img/{slug}.jpg", f"{SITE}/img/{slug}.jpg?resize=500%2C500"],
        "recipeYield": ["15", "15 - 20 people"],
        "prepTime": "PT60M",
        "cookTime": "PT2H35M",
        "totalTime": "PT3H35M",
        "recipeIngredient": [
            "3 kg / 6.5 lb  starchy potatoes",
            "2 1/2 cups (250g / 8 oz)  mozzarella cheese (, shredded)",
            "1 tsp salt",
        ],
        "recipeInstructions": [{"@type": "HowToStep", "text": "Bake it."}],
        "aggregateRating": {"@type": "AggregateRating", "ratingValue": "4.9", "ratingCount": "559"},
        "recipeCategory": ["Potato", "Side Dish"],
        "recipeCuisine": ["Western"],
        "keywords": "cheesy potato bake, crispy ptoato gratin",
    }
    recipe.update(overrides)
    graph = {
        "@context": "https://schema.org",
        "@graph": [
            {
                "@type": "Article",
                "headline": recipe["name"],
                "commentCount": 1354,
                "articleSection": ["Potato Recipes", "Christmas Sides: Warm &amp; Hearty"],
            },
            {"@type": "WebPage", "name": recipe["name"]},
            recipe,
        ],
    }
    return (
        "<html><head>"
        f'<link rel="canonical" href="{SITE}/{slug}/">'
        '<meta property="og:image" content="https://cdn.example/og.jpg">'
        f'<script type="application/ld+json">{json.dumps(graph)}</script>'
        "</head><body><h1>Hi</h1></body></html>"
    )


def article_html(slug: str) -> str:
    graph = {"@graph": [{"@type": "Article", "headline": slug, "commentCount": 5}]}
    return (
        f'<html><head><script type="application/ld+json">{json.dumps(graph)}</script></head>'
        "<body>Party write-up</body></html>"
    )


def sitemap_index(*children: str) -> str:
    items = "".join(f"<sitemap><loc>{SITE}/{c}</loc></sitemap>" for c in children)
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        f'<sitemapindex xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">{items}</sitemapindex>'
    )


def urlset(*pages: tuple[str, str]) -> str:
    items = "".join(
        f"<url><loc>{SITE}/{slug}/</loc><lastmod>{lastmod}</lastmod></url>"
        for slug, lastmod in pages
    )
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        f'<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">{items}</urlset>'
    )
