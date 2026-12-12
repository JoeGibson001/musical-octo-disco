"""Public API for the front end: /api/v1."""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from sqlalchemy import func, select

from app.deps import (
    ContentGate,
    DbDep,
    ImporterDep,
    SettingsDep,
    UserDep,
    ViewerDep,
    allowance_page,
    client_ip,
    csrf_protect,
    obsession_guard,
)
from app.models import ENTITY_CREATOR, Collection, Creator, Mood, Score, Source, Tag, User, Video
from app.schemas.feed import (
    CreatorFetchOut,
    CreatorPageOut,
    DeeperOut,
    FavouriteOut,
    FeedOut,
    FollowingNewOut,
    ScoreOut,
    SourceRef,
    VerdictIn,
    VerdictOut,
    VideoOut,
    ViewIn,
    ViewOut,
    avatar_url,
    obsession_out,
)
from app.schemas.users import LoginIn, MeOut, PasswordChangeIn, UserOut
from app.services import (
    auth,
    collections,
    creator_fetch,
    experiments,
    feed,
    follows,
    taste,
    users,
    verdicts,
    visibility,
)
from app.services.taste import feed_title

router = APIRouter(prefix="/api/v1", dependencies=[Depends(csrf_protect)])


@router.get("/auth/me", response_model=MeOut, tags=["auth"])
def me(
    request: Request, response: Response, viewer: ViewerDep, db: DbDep, settings: SettingsDep
) -> MeOut:
    """The logged-in user, or null for a guest. Also refreshes the cookies' expiry."""
    if viewer.session is not None:
        token = request.cookies.get(auth.SESSION_COOKIE, "")
        auth.set_session_cookies(response, token, viewer.session.csrf_token, settings)
    user = UserOut.model_validate(viewer.user) if viewer.user else None
    return MeOut(
        user=user,
        version=settings.version,
        watched_seconds=settings.watched_seconds,
        videos=visibility.videos_allowed(db, viewer.user),
    )


@router.post("/auth/login", response_model=MeOut, tags=["auth"])
def login(
    body: LoginIn,
    request: Request,
    response: Response,
    viewer: ViewerDep,
    db: DbDep,
    settings: SettingsDep,
) -> MeOut:
    try:
        user = auth.authenticate(
            db,
            username=body.username,
            password=body.password,
            ip=client_ip(request),
            settings=settings,
        )
    except auth.RateLimitedError as exc:
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS,
            "Too many failed logins. Try again later.",
            headers={"Retry-After": str(exc.retry_after)},
        ) from None
    except auth.InvalidCredentialsError:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Wrong username or password.") from None

    if viewer.session is not None:
        auth.end_session(db, viewer.session)
    token, session = auth.create_session(
        db,
        user,
        settings=settings,
        ip=client_ip(request),
        user_agent=request.headers.get("User-Agent"),
    )
    auth.set_session_cookies(response, token, session.csrf_token, settings)
    return MeOut(
        user=UserOut.model_validate(user),
        version=settings.version,
        watched_seconds=settings.watched_seconds,
        videos=visibility.videos_allowed(db, user),
    )


@router.post("/auth/logout", status_code=status.HTTP_204_NO_CONTENT, tags=["auth"])
def logout(viewer: ViewerDep, db: DbDep, settings: SettingsDep) -> Response:
    if viewer.session is not None:
        auth.end_session(db, viewer.session)
    response = Response(status_code=status.HTTP_204_NO_CONTENT)
    auth.clear_session_cookies(response, settings)
    return response


@router.post("/auth/password", status_code=status.HTTP_204_NO_CONTENT, tags=["auth"])
def change_password(
    body: PasswordChangeIn, user: UserDep, viewer: ViewerDep, db: DbDep, settings: SettingsDep
) -> Response:
    """Change your own password. Logs out your other devices."""
    try:
        users.change_own_password(
            db,
            user,
            current_password=body.current_password,
            new_password=body.new_password,
            settings=settings,
            keep_session_id=viewer.session.id if viewer.session else None,
        )
    except users.UserError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from None
    return Response(status_code=status.HTTP_204_NO_CONTENT)


_FILTER_MODELS = {
    "creator": Creator,
    "tag": Tag,
    "source": Source,
    "collection": Collection,
    "mood": Mood,
}
_HISTORY_TITLES = {
    "disliked": "Disliked",
    "history": "History",
    feed.FOLLOWING: "New from people you follow",
    feed.LIKE: "More like this",
}


@router.get("/feed", response_model=FeedOut, tags=["feed"], dependencies=[ContentGate])
def get_feed(
    viewer: ViewerDep,
    db: DbDep,
    settings: SettingsDep,
    importer: ImporterDep,
    filter: str | None = None,
    cursor: str | None = None,
    exclude: str | None = None,
    sort: str | None = None,
    new_only: bool | None = None,
    seed: int = Query(default=0, ge=0, le=2_000_000_000),
    limit: int = feed.PAGE_SIZE,
) -> FeedOut:
    """A page of the feed.

    Main feed (no filter): unwatched videos, ranked. For the next page, call again
    with exclude = the ids you already have (comma separated).
    Filtered feeds include watched videos; pass next_cursor back for the next page.
    filter = 'creator:<id>', 'tag:<id>', 'source:<id>', 'search:c<id>,t<id>,...' (a creator
    and/or tags, all on the video; only unwatched unless it ends ',all'), 'like:<video id>'
    (More like this, paged by exclusion), or for logged-in users 'collection:<id>',
    'mood:<id>', 'disliked', 'history' or 'following' (new from people you follow, paged
    by exclusion).
    Collections and moods use their stored sort and only-new switch; sort, new_only and
    seed (for shuffle) override them. Only-new feeds page by exclusion (next_cursor
    'more': send exclude like the main feed).
    """
    obsession = experiments.obsession_for(db, viewer.user) if viewer.user else None
    if obsession is not None:
        return _obsession_feed(
            viewer.user, db, settings, importer, obsession, filter, exclude, limit
        )
    view = None
    try:
        flt = feed.parse_filter(filter, feed.VIDEO_KINDS)
        rule = visibility.rule_for(db, viewer.user)
        deeper = None
        if flt is None:
            have = feed.parse_exclude(exclude)
            page = allowance_page(db, viewer.user, "video", have, limit)
            deeper = experiments.deeper_for(db, viewer.user, touch=True)
            videos, next_cursor = feed.main_feed(
                db,
                viewer.user,
                rule,
                settings,
                have,
                page,
                deeper=(deeper.mood, deeper.share) if deeper else None,
            )
        else:
            view = feed.view_for_filter(db, viewer.user, flt, sort, new_only, seed)
            videos, next_cursor = feed.filtered_feed(
                db,
                viewer.user,
                rule,
                flt,
                settings,
                cursor,
                limit,
                view,
                feed.parse_exclude(exclude),
            )
    except feed.FeedError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from None
    except feed.FeedNotFoundError:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not found.") from None
    title = None
    if flt is not None and flt.kind in _HISTORY_TITLES:
        title = _HISTORY_TITLES[flt.kind]
    elif flt is not None:
        title = feed_title(db, rule, flt, _FILTER_MODELS)
    ids = [v.id for v in videos]
    mine = verdicts.verdicts_for(db, viewer.user.id, ids) if viewer.user else {}
    hearts = collections.favourite_ids(db, viewer.user.id, ids) if viewer.user else set()
    signed_in = viewer.user is not None
    items = [VideoOut.from_video(v, mine.get(v.id), v.id in hearts, signed_in) for v in videos]
    if deeper is not None:
        inside = feed.in_mood_ids(db, deeper.mood, ids)
        for item in items:
            item.deeper = item.id in inside
    return FeedOut(
        items=items,
        deeper=DeeperOut(mood_id=deeper.mood.id, name=deeper.mood.name, share=deeper.share)
        if deeper
        else None,
        next_cursor=next_cursor,
        filter=str(flt) if flt else None,
        title=title,
        sort=view.sort if view else None,
        new_only=view.new_only if view else None,
    )


@router.get("/following/new", response_model=FollowingNewOut, tags=["feed"])
def following_new(user: UserDep, db: DbDep, settings: SettingsDep) -> FollowingNewOut:
    """How many new videos there are from creators you follow (the landing page shows
    it; their feed is filter=following)."""
    if not visibility.rule_for(db, user).videos:
        return FollowingNewOut(count=0)
    return FollowingNewOut(count=feed.following_count(db, user, settings))


def _obsession_feed(
    user: User,
    db: DbDep,
    settings: SettingsDep,
    importer: ImporterDep,
    obsession: experiments.Obsession,
    filter: str | None,
    exclude: str | None,
    limit: int,
) -> FeedOut:
    """Experimental obsession mode: only the creator's videos until it ends, watched and
    liked ones too, looping in a shuffle once the app has them all. Asks the importer for
    more of the creator as it goes."""
    if filter:
        obsession_guard(db, user, None)  # 423: nothing else until it ends
    rule = visibility.rule_for(db, user)
    videos, unseen = experiments.obsession_feed(
        db, user, rule, obsession, exclude, max(1, min(limit, feed.PAGE_SIZE * 3))
    )
    experiments.maybe_fetch_more(
        db, user, obsession, importer, settings.request_import_limit, unseen
    )
    ids = [v.id for v in videos]
    mine = verdicts.verdicts_for(db, user.id, ids)
    hearts = collections.favourite_ids(db, user.id, ids)
    return FeedOut(
        items=[VideoOut.from_video(v, mine.get(v.id), v.id in hearts) for v in videos],
        next_cursor="more",
        filter=None,
        title=None,
        obsession=obsession_out(obsession.creator, obsession.until),
    )


def _video_or_404(db: DbDep, user: User | None, video_id: int) -> Video:
    video = feed.viewable_video(db, user, video_id)
    if video is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Video not found.")
    return video


@router.get(
    "/videos/{video_id}", response_model=VideoOut, tags=["feed"], dependencies=[ContentGate]
)
def get_video(video_id: int, viewer: ViewerDep, db: DbDep) -> VideoOut:
    video = _video_or_404(db, viewer.user, video_id)
    obsession_guard(db, viewer.user, video.creator_id)
    if viewer.user is None:
        out = VideoOut.from_video(video, signed_in=False)
    else:
        mine = verdicts.get_verdict(db, viewer.user.id, video.id)
        hearts = collections.favourite_ids(db, viewer.user.id, [video.id])
        out = VideoOut.from_video(video, mine.value if mine else None, video.id in hearts)
    if out.creator is not None:
        out.creator.video_count = feed.creator_video_count(db, viewer.user, out.creator.id)
    return out


def _creator_or_404(db: DbDep, user: User | None, creator_id: int) -> Creator:
    """A creator this viewer may see: not hidden, from a source they can see (so with
    videos off, never a video creator). Anyone else's is 404, like one that doesn't
    exist, so the answer says nothing about it."""
    creator = db.get(Creator, creator_id)
    if (
        creator is None
        or creator.is_hidden
        or not visibility.rule_for(db, user).allows(creator.source_id)
    ):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Creator not found.")
    obsession_guard(db, user, creator.id)
    return creator


@router.get(
    "/creators/{creator_id}",
    response_model=CreatorPageOut,
    tags=["feed"],
    dependencies=[ContentGate],
)
def get_creator(creator_id: int, viewer: ViewerDep, db: DbDep) -> CreatorPageOut:
    """A creator's page (their videos come from the feed: filter=creator:<id>&sort=newest)."""
    user = viewer.user
    creator = _creator_or_404(db, user, creator_id)
    source = db.get(Source, creator.source_id)
    can_follow = bool(user is not None and user.can_request)
    return CreatorPageOut(
        id=creator.id,
        name=creator.name,
        handle=creator.handle,
        avatar_url=avatar_url(creator),
        source=SourceRef(id=source.id, name=source.name, links=False),
        video_count=feed.creator_video_count(db, user, creator.id),
        can_fetch=user is not None,
        can_follow=can_follow,
        following=follows.is_following(db, user.id, creator.id) if can_follow else None,
    )


@router.post(
    "/creators/{creator_id}/fetch",
    response_model=CreatorFetchOut,
    tags=["feed"],
    dependencies=[ContentGate],
)
def fetch_creator(
    creator_id: int, user: UserDep, db: DbDep, settings: SettingsDep, importer: ImporterDep
) -> CreatorFetchOut:
    """Opening a creator's videos: ask the importer for more of them (at most one fetch
    per creator every few minutes, deeper each time). Then poll GET with `after`."""
    creator = _creator_or_404(db, user, creator_id)
    # The newest video the viewer can see (not every video's), to poll from.
    visible = feed.visible_videos(visibility.rule_for(db, user)).subquery()
    after = db.scalar(select(func.max(visible.c.id))) or 0
    state = creator_fetch.start(db, user, creator, importer, settings.request_import_limit)
    return CreatorFetchOut(
        status=state.status, after=after, new=state.new, exhausted=state.exhausted
    )


@router.get(
    "/creators/{creator_id}/fetch",
    response_model=CreatorFetchOut,
    tags=["feed"],
    dependencies=[ContentGate],
)
def creator_fetch_status(
    creator_id: int,
    user: UserDep,
    db: DbDep,
    importer: ImporterDep,
    after: int = Query(default=0, ge=0),
) -> CreatorFetchOut:
    """How the creator's fetch is going, and their videos registered since `after`."""
    creator = _creator_or_404(db, user, creator_id)
    state = creator_fetch.status(db, creator.id, importer)
    videos = db.scalars(
        feed.visible_videos(visibility.rule_for(db, user))
        .where(Video.creator_id == creator.id, Video.id > after)
        .order_by(Video.id)
        .limit(50)
    ).all()
    ids = [v.id for v in videos]
    mine = verdicts.verdicts_for(db, user.id, ids)
    hearts = collections.favourite_ids(db, user.id, ids)
    return CreatorFetchOut(
        status=state.status,
        new=state.new,
        exhausted=state.exhausted,
        after=max(ids, default=after),
        items=[VideoOut.from_video(v, mine.get(v.id), v.id in hearts) for v in videos],
    )


@router.put("/videos/{video_id}/verdict", response_model=VerdictOut, tags=["verdicts"])
def put_verdict(video_id: int, body: VerdictIn, user: UserDep, db: DbDep) -> VerdictOut:
    """Like or dislike. Liking adds the video to your Liked collection."""
    video = _video_or_404(db, user, video_id)
    previous = verdicts.set_verdict(db, user, video, body.value)
    return VerdictOut(video_id=video.id, verdict=body.value, previous=previous)  # type: ignore[arg-type]


@router.delete("/videos/{video_id}/verdict", response_model=VerdictOut, tags=["verdicts"])
def delete_verdict(video_id: int, user: UserDep, db: DbDep) -> VerdictOut:
    video = _video_or_404(db, user, video_id)
    previous = verdicts.clear_verdict(db, user, video)
    return VerdictOut(video_id=video.id, verdict=None, previous=previous)  # type: ignore[arg-type]


@router.put("/videos/{video_id}/favourite", response_model=FavouriteOut, tags=["collections"])
def put_favourite(video_id: int, user: UserDep, db: DbDep) -> FavouriteOut:
    """Add the video to your Favourites (the heart in the player)."""
    video = _video_or_404(db, user, video_id)
    collections.set_favourite(db, user.id, video.id, True)
    return FavouriteOut(video_id=video.id, favourite=True)


@router.delete("/videos/{video_id}/favourite", response_model=FavouriteOut, tags=["collections"])
def delete_favourite(video_id: int, user: UserDep, db: DbDep) -> FavouriteOut:
    video = _video_or_404(db, user, video_id)
    collections.set_favourite(db, user.id, video.id, False)
    return FavouriteOut(video_id=video.id, favourite=False)


@router.post("/videos/{video_id}/view", response_model=ViewOut, tags=["verdicts"])
def post_view(
    video_id: int, body: ViewIn, user: UserDep, db: DbDep, settings: SettingsDep
) -> ViewOut:
    """Record how long you watched. After WATCHED_SECONDS, or once you've scrolled on
    past it (passed), it leaves your main feed."""
    video = _video_or_404(db, user, video_id)
    watched = verdicts.record_view(
        db, user, video, body.watched_s, body.completed, settings, passed=body.passed
    )
    experiments.deeper_for(db, user, touch=True)  # watching keeps a Go deeper session going
    return ViewOut(video_id=video.id, watched=watched)


@router.get("/scores", response_model=list[ScoreOut], tags=["taste"])
def get_scores(
    user: UserDep, db: DbDep, type: Literal["creator", "tag"] = "creator", limit: int = 100
) -> list[ScoreOut]:
    """Your taste scores, best first."""
    model = Creator if type == ENTITY_CREATOR else Tag
    hidden = taste.hidden_ids(db, user.id, type)
    rows = db.execute(
        select(Score, model.name)
        .join(model, model.id == Score.entity_id)
        .where(Score.user_id == user.id, Score.entity_type == type)
        .order_by(Score.score.desc(), (Score.likes + Score.dislikes).desc())
    ).all()
    # Only creators and tags you can still see by name.
    seen = taste.visible_ids(
        db, visibility.rule_for(db, user), type, [score.entity_id for score, _ in rows]
    )
    rows = [row for row in rows if row[0].entity_id in seen][: max(1, min(limit, 500))]
    return [
        ScoreOut(
            entity_type=type,
            entity_id=score.entity_id,
            name=name,
            likes=score.likes,
            dislikes=score.dislikes,
            score=round(score.score, 4),
            hidden=score.entity_id in hidden,
        )
        for score, name in rows
    ]
