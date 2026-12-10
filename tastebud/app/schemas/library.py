"""Collections, moods and the Taste screen."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

EntityType = Literal["creator", "tag"]
CollectionKind = Literal["liked", "favourites", "custom"]
# How a collection or mood feed is sorted ("added" is collections only).
FeedSort = Literal["added", "popular", "newest", "oldest", "shuffle"]


class CollectionOut(BaseModel):
    id: int
    name: str
    kind: CollectionKind
    sort_order: int
    count: int
    cover_url: str | None
    # Can videos be added and removed by hand? (Not Liked: likes fill it.)
    can_add: bool
    # Can it be renamed and deleted? (Custom ones only.)
    editable: bool
    # Whether it holds the video or recipe asked about (GET /collections?video_id=...
    # or ?recipe_id=...).
    contains: bool | None = None
    # Recipes in it (count is videos).
    recipe_count: int = 0
    # Its feed: the sort and whether it shows only new (unwatched / unjudged) ones.
    feed_sort: FeedSort = "shuffle"
    new_only: bool = False


class CollectionIn(BaseModel):
    name: str = Field(min_length=1, max_length=100)


class CollectionPatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=100)
    sort_order: int | None = Field(default=None, ge=0, le=100_000)
    feed_sort: FeedSort | None = None
    new_only: bool | None = None


class CollectionItemOut(BaseModel):
    collection_id: int
    video_id: int
    contains: bool


class RuleIn(BaseModel):
    entity_type: EntityType
    entity_id: int


class RuleOut(RuleIn):
    name: str


class MoodIn(BaseModel):
    name: str = Field(min_length=1, max_length=60)
    icon: str = Field(default="", max_length=16)
    rules: list[RuleIn] = Field(default_factory=list, max_length=100)
    feed_sort: FeedSort | None = None
    new_only: bool = True
    # "exclude": everything except these creators and tags.
    mode: Literal["include", "exclude"] = "include"


class MoodPatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=60)
    icon: str | None = Field(default=None, max_length=16)
    sort_order: int | None = Field(default=None, ge=0, le=100_000)
    rules: list[RuleIn] | None = Field(default=None, max_length=100)
    feed_sort: FeedSort | None = None
    new_only: bool | None = None
    mode: Literal["include", "exclude"] | None = None


class MoodOut(BaseModel):
    id: int
    name: str
    icon: str
    # "following": built in, holds the creators you follow (not renamed, edited or deleted)
    kind: Literal["custom", "following"] = "custom"
    mode: Literal["include", "exclude"] = "include"
    sort_order: int
    rules: list[RuleOut]
    feed_sort: FeedSort = "popular"
    new_only: bool = True
    # Like collections: how many videos and recipes you can see in it, and a cover (the
    # thumbnail of its most popular video, or recipe when it has no videos).
    count: int = 0
    recipe_count: int = 0
    cover_url: str | None = None


class EntityOut(BaseModel):
    entity_type: EntityType
    id: int
    name: str
    handle: str | None
    video_count: int
    recipe_count: int = 0


class HiddenOut(BaseModel):
    entity_type: EntityType
    entity_id: int
    name: str
