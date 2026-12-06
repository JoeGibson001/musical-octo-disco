"""Linked accounts: /api/v1/links."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, Field


class LinkOut(BaseModel):
    user_id: int
    username: str
    linked_at: datetime
    you_like: int
    they_like: int
    both_like: int
    to_try: int


class LinksOut(BaseModel):
    links: list[LinkOut]
    # When your current link code runs out (None: you have no code waiting).
    invite_expires_at: datetime | None
    max_links: int


class InviteOut(BaseModel):
    code: str
    expires_at: datetime


class LinkIn(BaseModel):
    code: str = Field(min_length=1, max_length=32)
