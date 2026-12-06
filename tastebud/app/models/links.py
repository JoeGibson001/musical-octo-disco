"""Linked accounts: two users who share their recipe likes, so they can see which
recipes they both like ("It's a match")."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import CheckConstraint, ForeignKey, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base, UTCDateTime, utcnow


class AccountLink(Base):
    """One link between two users, stored once with the lower user id first.

    a_seen_at / b_seen_at: when each side last saw their new matches, so a match the
    other person made while you were away can be shown the next time you open Recipes.
    """

    __tablename__ = "account_links"
    __table_args__ = (
        UniqueConstraint("user_a_id", "user_b_id"),
        CheckConstraint("user_a_id < user_b_id", name="ordered"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_a_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    user_b_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    a_seen_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    b_seen_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


class LinkInvite(Base):
    """A short-lived code one user gives another to link their accounts. Only the
    code's SHA-256 is stored. One per user: making a new one replaces the old."""

    __tablename__ = "link_invites"

    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    code_hash: Mapped[str] = mapped_column(String(64), unique=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    expires_at: Mapped[datetime] = mapped_column(UTCDateTime)
