"""FastAPI dependencies: settings, DB session and the API bearer token."""

from __future__ import annotations

import hmac
from collections.abc import Iterator
from typing import Annotated

from fastapi import Depends, HTTPException, Request, status
from sqlalchemy.orm import Session

from app.config import Settings


def get_settings(request: Request) -> Settings:
    return request.app.state.settings


def get_db(request: Request) -> Iterator[Session]:
    with request.app.state.sessionmaker() as db:
        yield db


SettingsDep = Annotated[Settings, Depends(get_settings)]
DbDep = Annotated[Session, Depends(get_db)]


def bearer_token_matches(request: Request, expected: str) -> bool:
    scheme, _, token = request.headers.get("Authorization", "").partition(" ")
    if not expected or scheme.lower() != "bearer" or not token:
        return False
    return hmac.compare_digest(token.strip().encode(), expected.encode())


def require_api_token(request: Request, settings: SettingsDep) -> None:
    if not bearer_token_matches(request, settings.api_token):
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED,
            "Invalid or missing token.",
            headers={"WWW-Authenticate": "Bearer"},
        )
