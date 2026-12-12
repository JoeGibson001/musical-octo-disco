"""What the player sees: videos in the feed, and visibility rules for the admin."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

from app.models import Creator, Video
from app.services.sources import link_hosts
from app.services.visibility import Rule


def avatar_url(creator: Creator) -> str | None:
    """Where the front end loads a creator's profile picture.

    Always set: without a picture from the source it serves the thumbnail of their
    most popular video (404 if they have none, and the app hides the image).
    """
    return f"/media/avatars/{creator.id}"


class CreatorRef(BaseModel):
    id: int
    name: str
    handle: str | None
    url: str | None
    avatar_url: str | None = None
    # How many of their videos the viewer can see (only on GET /videos/{id}).
    video_count: int | None = None


class SourceRef(BaseModel):
    id: int
    name: str
    # False when an admin has turned off links to this site: no "Open on" button,
    # and links in descriptions to link_hosts (or their subdomains) show as text.
    links: bool = True
    link_hosts: list[str] = Field(default_factory=list)


class TagRef(BaseModel):
    id: int
    name: str


class MetricsOut(BaseModel):
    view_count: int | None
    like_count: int | None
    comment_count: int | None
    repost_count: int | None
    fetched_at: datetime | None


class FoundByOut(BaseModel):
    """The importer job that found the video and why it ran: a watch, a followed
    creator, Fetch more, a one-off import or obsession mode."""

    kind: str
    label: str | None  # the watch's name, or the URL the job imported
    job_id: int | None
    by: str | None = None  # who asked (fetch, import, obsession); not shown to guests

    @classmethod
    def from_video(
        cls, video: Video, show_by: bool = True, links: bool = True
    ) -> FoundByOut | None:
        if video.found_kind is None:
            return None
        label = video.found_label
        if label and not links and label.startswith(("http://", "https://")):
            label = None  # the source's links are off: no URLs to it
        return cls(
            kind=video.found_kind,
            label=label,
            job_id=video.found_job_id,
            by=video.found_by_user if show_by else None,
        )


class VideoOut(BaseModel):
    id: int
    title: str
    description: str
    # None when the source's links are off.
    original_url: str | None
    creator: CreatorRef | None
    source: SourceRef
    tags: list[TagRef]
    duration_s: float | None
    width: int | None
    height: int | None
    published_at: datetime | None
    metrics: MetricsOut
    video_url: str
    thumb_url: str | None
    # The viewer's own verdict (null for guests or no verdict).
    verdict: Literal["like", "dislike"] | None = None
    # Whether it is in the viewer's Favourites (the heart in the player).
    favourite: bool = False
    found_by: FoundByOut | None = None
    # Experimental Go deeper: it's from the mood being let in (the player outlines it).
    deeper: bool = False

    @classmethod
    def from_video(
        cls,
        video: Video,
        verdict: str | None = None,
        favourite: bool = False,
        signed_in: bool = True,
    ) -> VideoOut:
        creator = video.creator
        links = video.source.show_links
        return cls(
            id=video.id,
            title=video.title,
            description=video.description,
            original_url=video.original_url if links else None,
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
                id=video.source.id,
                name=video.source.name,
                links=links,
                link_hosts=link_hosts(video.source),
            ),
            tags=sorted(
                (TagRef(id=t.id, name=t.name) for t in video.tags if not t.is_hidden),
                key=lambda t: t.name,
            ),
            duration_s=video.duration_s,
            width=video.width,
            height=video.height,
            published_at=video.published_at,
            metrics=MetricsOut(
                view_count=video.view_count,
                like_count=video.like_count,
                comment_count=video.comment_count,
                repost_count=video.repost_count,
                fetched_at=video.metrics_fetched_at,
            ),
            video_url=f"/media/videos/{video.id}",
            thumb_url=f"/media/thumbs/{video.id}" if video.thumb_path else None,
            verdict=verdict,  # type: ignore[arg-type]
            favourite=favourite,
            found_by=FoundByOut.from_video(video, show_by=signed_in, links=links),
        )


class CreatorPageOut(BaseModel):
    """A creator's page: who they are and how many of their videos the viewer can see.
    Only for creators the viewer can see (else 404), and never a link to the site."""

    id: int
    name: str
    handle: str | None
    avatar_url: str
    source: SourceRef
    video_count: int
    # Signed in: they can ask for more of the creator. Requesters and admins: they can
    # follow, and following says whether they do (None for everyone else).
    can_fetch: bool = False
    can_follow: bool = False
    following: bool | None = None


class CreatorFetchOut(BaseModel):
    """Opening a creator's videos asks the importer for more of them. status: queued,
    running, done or failed (the importer job), recent (one ran a moment ago) or none.
    after: the newest video id when it started; poll with it for the videos since."""

    status: str
    after: int
    # Done (or recent): how many new videos it brought, and whether that's all of the
    # creator's videos there are to get.
    new: int | None = None
    exhausted: bool = False
    # Polling: the creator's videos (the viewer can see) registered after `after`.
    items: list[VideoOut] = Field(default_factory=list)


class ObsessionOut(BaseModel):
    """Experimental obsession mode: the only creator in the feed until `until`."""

    creator_id: int
    name: str  # @handle, or the name if there's no handle
    avatar_url: str
    until: datetime


class DeeperOut(BaseModel):
    mood_id: int
    name: str
    share: float


class FollowingNewOut(BaseModel):
    count: int


class FeedOut(BaseModel):
    items: list[VideoOut]
    next_cursor: str | None
    filter: str | None
    # A short label for a filtered feed, e.g. the creator's or tag's name.
    title: str | None = None
    # Collections and moods: the sort in use and whether it shows only new ones.
    sort: str | None = None
    new_only: bool | None = None
    # Set while the experimental obsession mode is on: the feed is only this creator.
    obsession: ObsessionOut | None = None
    # Experimental Go deeper (main feed): the mood and how much of the feed it has now.
    deeper: DeeperOut | None = None


VisibilityMode = Literal["all", "all_except", "only"]


class VisibilityIn(BaseModel):
    mode: VisibilityMode
    source_ids: list[int] = Field(default_factory=list, max_length=1000)
    # False: recipes only (every video source hidden, the app opens on Recipes).
    videos: bool = True


class VisibilityOut(BaseModel):
    subject: str
    user_id: int | None
    username: str | None
    mode: VisibilityMode
    source_ids: list[int]
    videos: bool
    # False: a limited admin can't change it (it reaches past their own sources).
    can_edit: bool = True

    @classmethod
    def build(
        cls,
        subject: str,
        user_id: int | None,
        username: str | None,
        rule: Rule,
        can_edit: bool = True,
    ):
        return cls(
            subject=subject,
            user_id=user_id,
            username=username,
            mode=rule.mode,  # type: ignore[arg-type]
            source_ids=sorted(rule.source_ids) if can_edit else [],
            videos=rule.videos,
            can_edit=can_edit,
        )


VerdictValue = Literal["like", "dislike"]


class VerdictIn(BaseModel):
    value: VerdictValue


class VerdictOut(BaseModel):
    video_id: int
    verdict: VerdictValue | None
    # What it was before this change, so the client can undo it.
    previous: VerdictValue | None


class FavouriteOut(BaseModel):
    video_id: int
    favourite: bool


class ViewIn(BaseModel):
    watched_s: float = Field(ge=0, le=86400)
    completed: bool = False
    # The user scrolled on past it: it leaves the main feed however short the look was.
    passed: bool = False


class ViewOut(BaseModel):
    video_id: int
    watched: bool


class ScoreOut(BaseModel):
    entity_type: Literal["creator", "tag"]
    entity_id: int
    name: str
    likes: int
    dislikes: int
    score: float
    hidden: bool = False


def obsession_out(creator: Creator, until: datetime) -> ObsessionOut:
    return ObsessionOut(
        creator_id=creator.id,
        name=f"@{creator.handle}" if creator.handle else creator.name,
        avatar_url=f"/media/avatars/{creator.id}",
        until=until,
    )
