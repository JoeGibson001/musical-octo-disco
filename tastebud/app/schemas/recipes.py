"""Recipes: what the importer sends, what the card feed and the admin page see."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Literal

from pydantic import BaseModel, Field, field_validator

from app.models import Recipe
from app.schemas.feed import CreatorRef, SourceRef, TagRef, avatar_url
from app.services.sources import link_hosts


def _aware(value: datetime | None) -> datetime | None:
    if value is not None and value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value


# --- from the importer (POST /internal/recipes) ------------------------------------------


class RecipeCreatorIn(BaseModel):
    name: str = Field(min_length=1, max_length=255)


class RecipeMetricsIn(BaseModel):
    rating_value: float | None = Field(default=None, ge=0, le=5)
    rating_count: int | None = Field(default=None, ge=0)
    comment_count: int | None = Field(default=None, ge=0)
    fetched_at: datetime | None = None

    @field_validator("fetched_at")
    @classmethod
    def ensure_aware(cls, value: datetime | None) -> datetime | None:
        return _aware(value)

    def is_empty(self) -> bool:
        return (
            self.rating_value is None and self.rating_count is None and (self.comment_count is None)
        )


def _short_list(values: list[str], limit: int, length: int = 100) -> list[str]:
    return [str(v)[:length] for v in values[:limit]]


class RecipeIn(BaseModel):
    """A scraped recipe. Paths are relative to the media root."""

    platform: str = Field(pattern=r"^[a-z0-9_]{1,64}$")
    external_id: str = Field(min_length=1, max_length=255)
    original_url: str = Field(max_length=2048, pattern=r"^https?://")
    title: str = Field(default="", max_length=1024)
    description: str = Field(default="", max_length=20_000)
    creator: RecipeCreatorIn | None = None
    thumb_path: str | None = Field(default=None, max_length=1024)
    metadata_path: str | None = Field(default=None, max_length=1024)
    ingredients: list[str] = Field(default_factory=list)
    ingredient_tags: list[str] = Field(default_factory=list)
    courses: list[str] = Field(default_factory=list)
    cuisines: list[str] = Field(default_factory=list)
    categories: list[str] = Field(default_factory=list)
    prep_min: int | None = Field(default=None, ge=0)
    cook_min: int | None = Field(default=None, ge=0)
    total_min: int | None = Field(default=None, ge=0)
    servings: str | None = None
    published_at: datetime | None = None
    metrics: RecipeMetricsIn | None = None

    @field_validator("published_at")
    @classmethod
    def ensure_aware(cls, value: datetime | None) -> datetime | None:
        return _aware(value)

    @field_validator("ingredients")
    @classmethod
    def cap_ingredients(cls, value: list[str]) -> list[str]:
        return _short_list(value, 200, 500)

    @field_validator("ingredient_tags", "courses", "cuisines", "categories")
    @classmethod
    def cap_tags(cls, value: list[str]) -> list[str]:
        return _short_list(value, 50)

    @field_validator("servings")
    @classmethod
    def cap_servings(cls, value: str | None) -> str | None:
        return value[:100] if value else None


class RecipeRegisteredOut(BaseModel):
    id: int
    created: bool


class RecipeMetricsItemIn(RecipeMetricsIn):
    platform: str = Field(pattern=r"^[a-z0-9_]{1,64}$")
    external_id: str = Field(min_length=1, max_length=255)


class RecipeMetricsBulkIn(BaseModel):
    items: list[RecipeMetricsItemIn] = Field(max_length=2000)


# --- the card feed -----------------------------------------------------------------------


class RecipeTagRef(TagRef):
    kind: str


class RecipeOut(BaseModel):
    id: int
    title: str
    description: str
    # None when the source's links are off.
    original_url: str | None
    creator: CreatorRef | None
    source: SourceRef
    tags: list[RecipeTagRef]
    ingredients: list[str]
    prep_min: int | None
    cook_min: int | None
    total_min: int | None
    servings: str | None
    rating_value: float | None
    rating_count: int | None
    comment_count: int | None
    published_at: datetime | None
    thumb_url: str | None
    verdict: Literal["like", "dislike"] | None = None
    favourite: bool = False

    @classmethod
    def from_recipe(
        cls,
        recipe: Recipe,
        tag_kinds: dict[int, str],
        verdict: str | None = None,
        favourite: bool = False,
    ) -> RecipeOut:
        creator = recipe.creator
        links = recipe.source.show_links
        try:
            ingredients = [str(i) for i in json.loads(recipe.ingredients or "[]")]
        except ValueError:
            ingredients = []
        return cls(
            id=recipe.id,
            title=recipe.title,
            description=recipe.description,
            original_url=recipe.original_url if links else None,
            creator=(
                CreatorRef(
                    id=creator.id,
                    name=creator.name,
                    handle=creator.handle,
                    url=creator.url if links else None,
                    avatar_url=avatar_url(creator),
                )
                if creator
                else None
            ),
            source=SourceRef(
                id=recipe.source.id,
                name=recipe.source.name,
                links=links,
                link_hosts=link_hosts(recipe.source),
            ),
            tags=sorted(
                (
                    RecipeTagRef(id=t.id, name=t.name, kind=tag_kinds.get(t.id, "ingredient"))
                    for t in recipe.tags
                    if not t.is_hidden
                ),
                key=lambda t: (t.kind, t.name),
            ),
            ingredients=ingredients,
            prep_min=recipe.prep_min,
            cook_min=recipe.cook_min,
            total_min=recipe.total_min,
            servings=recipe.servings,
            rating_value=recipe.rating_value,
            rating_count=recipe.rating_count,
            comment_count=recipe.comment_count,
            published_at=recipe.published_at,
            thumb_url=f"/media/recipe-thumbs/{recipe.id}" if recipe.thumb_path else None,
            verdict=verdict,  # type: ignore[arg-type]
            favourite=favourite,
        )


class RecipeFeedOut(BaseModel):
    items: list[RecipeOut]
    next_cursor: str | None
    filter: str | None
    title: str | None = None
    category: int | None = None
    sort: str | None = None
    new_only: bool | None = None


class RecipeCategoryOut(BaseModel):
    id: int
    name: str
    kind: str
    count: int


class RecipeCategoriesOut(BaseModel):
    items: list[RecipeCategoryOut]


class LinkedUserRef(BaseModel):
    id: int
    username: str


class RecipeVerdictOut(BaseModel):
    recipe_id: int
    verdict: Literal["like", "dislike"] | None
    previous: Literal["like", "dislike"] | None
    # Linked accounts that like it too, when this verdict just made it a like: "It's a match".
    matches: list[LinkedUserRef] = []


class NewMatchOut(BaseModel):
    recipe: RecipeOut
    user: LinkedUserRef


class NewMatchesOut(BaseModel):
    items: list[NewMatchOut]
    total: int


class RecipeFavouriteOut(BaseModel):
    recipe_id: int
    favourite: bool


class RecipeCollectionItemOut(BaseModel):
    collection_id: int
    recipe_id: int
    contains: bool


# --- admin -------------------------------------------------------------------------------


class RecipeAdminOut(BaseModel):
    id: int
    title: str
    source_id: int
    source_name: str
    creator_id: int | None
    creator_name: str | None
    status: str
    thumb_url: str | None
    rating_value: float | None
    rating_count: int | None
    comment_count: int | None
    popularity: float | None
    published_at: datetime | None
    imported_at: datetime
    user_likes: int
    user_dislikes: int
    tags: list[RecipeTagRef]


class RecipePage(BaseModel):
    items: list[RecipeAdminOut]
    total: int


class RecipePatch(BaseModel):
    status: Literal["ready", "hidden"] | None = None
    title: str | None = Field(default=None, min_length=1, max_length=1024)
