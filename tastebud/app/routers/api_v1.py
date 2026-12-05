"""Public API for the front end: /api/v1."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status

from app.deps import (
    DbDep,
    SettingsDep,
    UserDep,
    ViewerDep,
    client_ip,
    csrf_protect,
)
from app.models import Creator, Source, Tag
from app.schemas.feed import FeedOut, VideoOut
from app.schemas.users import LoginIn, MeOut, PasswordChangeIn, UserOut
from app.services import auth, feed, users, visibility

router = APIRouter(prefix="/api/v1", dependencies=[Depends(csrf_protect)])


@router.get("/auth/me", response_model=MeOut, tags=["auth"])
def me(request: Request, response: Response, viewer: ViewerDep, settings: SettingsDep) -> MeOut:
    """The logged-in user, or null for a guest. Also refreshes the cookies' expiry."""
    if viewer.session is not None:
        token = request.cookies.get(auth.SESSION_COOKIE, "")
        auth.set_session_cookies(response, token, viewer.session.csrf_token, settings)
    user = UserOut.model_validate(viewer.user) if viewer.user else None
    return MeOut(user=user, version=settings.version)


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
    return MeOut(user=UserOut.model_validate(user), version=settings.version)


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


_FILTER_MODELS = {"creator": Creator, "tag": Tag, "source": Source}


@router.get("/feed", response_model=FeedOut, tags=["feed"])
def get_feed(
    viewer: ViewerDep,
    db: DbDep,
    filter: str | None = None,
    cursor: str | None = None,
    limit: int = feed.PAGE_SIZE,
) -> FeedOut:
    """A page of the feed. Pass next_cursor back to get the following page.

    filter: 'creator:<id>', 'tag:<id>' or 'source:<id>'.
    """
    try:
        flt = feed.parse_filter(filter)
        rule = visibility.rule_for(db, viewer.user)
        videos, next_cursor = feed.feed_page(db, rule, flt, cursor, limit)
    except feed.FeedError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from None
    title = None
    if flt is not None:
        entity = db.get(_FILTER_MODELS[flt.kind], flt.id)
        title = getattr(entity, "name", None)
        if flt.kind == "tag" and title:
            title = f"#{title}"
    return FeedOut(
        items=[VideoOut.from_video(v) for v in videos],
        next_cursor=next_cursor,
        filter=str(flt) if flt else None,
        title=title,
    )


@router.get("/videos/{video_id}", response_model=VideoOut, tags=["feed"])
def get_video(video_id: int, viewer: ViewerDep, db: DbDep) -> VideoOut:
    video = feed.viewable_video(db, viewer.user, video_id)
    if video is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Video not found.")
    return VideoOut.from_video(video)
