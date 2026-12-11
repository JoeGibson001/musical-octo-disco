"""Schemas for the advanced admin page: videos, tags and creators."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

from app.schemas.feed import FoundByOut, avatar_url
from app.services.catalogue import CreatorRow, TagRow, VideoRow


class TagRef(BaseModel):
    id: int
    name: str


class VideoAdminOut(BaseModel):
    id: int
    title: str
    platform: str
    external_id: str
    original_url: str
    source_id: int
    source_name: str
    creator_id: int | None
    creator_name: str | None
    tags: list[TagRef]
    status: str
    published_at: datetime | None
    imported_at: datetime
    duration_s: float | None
    popularity: float | None
    view_count: int | None
    like_count: int | None
    comment_count: int | None
    # Likes and dislikes from Tastebud's users (not the source site's counts).
    user_likes: int
    user_dislikes: int
    thumb_url: str | None
    found_by: FoundByOut | None = None

    @classmethod
    def build(cls, row: VideoRow) -> VideoAdminOut:
        v = row.video
        return cls(
            id=v.id,
            title=v.title,
            platform=v.platform,
            external_id=v.external_id,
            original_url=v.original_url,
            source_id=v.source_id,
            source_name=v.source.name,
            creator_id=v.creator_id,
            creator_name=v.creator.name if v.creator else None,
            tags=[TagRef(id=t.id, name=t.name) for t in sorted(v.tags, key=lambda t: t.name)],
            status=v.status,
            published_at=v.published_at,
            imported_at=v.imported_at,
            duration_s=v.duration_s,
            popularity=v.popularity,
            view_count=v.view_count,
            like_count=v.like_count,
            comment_count=v.comment_count,
            user_likes=row.user_likes,
            user_dislikes=row.user_dislikes,
            thumb_url=f"/media/thumbs/{v.id}" if v.thumb_path else None,
            found_by=FoundByOut.from_video(v),
        )


class VideoPage(BaseModel):
    total: int
    items: list[VideoAdminOut]


class VideoPatch(BaseModel):
    title: str | None = Field(default=None, max_length=1024)
    tags: list[str] | None = Field(default=None, max_length=100)
    status: Literal["ready", "hidden"] | None = None


class TagAdminOut(BaseModel):
    id: int
    name: str
    is_hidden: bool
    videos: int
    user_likes: int
    user_dislikes: int
    # Merge rules: names merged into this tag, which imports turn into it.
    aliases: list[str] = []

    @classmethod
    def build(cls, row: TagRow) -> TagAdminOut:
        return cls(
            id=row.tag.id,
            name=row.tag.name,
            is_hidden=row.tag.is_hidden,
            videos=row.videos,
            user_likes=row.user_likes,
            user_dislikes=row.user_dislikes,
            aliases=[a.name for a in row.tag.aliases],
        )


class TagPage(BaseModel):
    total: int
    items: list[TagAdminOut]


class TagPatch(BaseModel):
    name: str | None = Field(default=None, max_length=200)
    is_hidden: bool | None = None


class MergeIn(BaseModel):
    """Fold source_ids into target_id."""

    target_id: int
    source_ids: list[int] = Field(min_length=1, max_length=500)


class CreatorAdminOut(BaseModel):
    id: int
    name: str
    handle: str | None
    url: str | None
    source_id: int
    source_name: str
    avatar_url: str | None
    follower_count: int | None
    is_hidden: bool
    videos: int
    user_likes: int
    user_dislikes: int
    obsessions: int = 0  # times users picked them in obsession mode
    follows: int = 0  # Tastebud users following them (not the site's followers)

    @classmethod
    def build(cls, row: CreatorRow) -> CreatorAdminOut:
        c = row.creator
        return cls(
            id=c.id,
            name=c.name,
            handle=c.handle,
            url=c.url,
            avatar_url=avatar_url(c),
            source_id=c.source_id,
            source_name=c.source.name,
            follower_count=c.follower_count,
            is_hidden=c.is_hidden,
            videos=row.videos,
            user_likes=row.user_likes,
            user_dislikes=row.user_dislikes,
            obsessions=row.obsessions,
            follows=row.follows,
        )


class CreatorPage(BaseModel):
    total: int
    items: list[CreatorAdminOut]


class CreatorPatch(BaseModel):
    name: str | None = Field(default=None, max_length=255)
    is_hidden: bool | None = None
