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
from app.schemas.users import LoginIn, MeOut, PasswordChangeIn, UserOut
from app.services import auth, users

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
