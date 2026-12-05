"""Which sources each viewer (guests, or one user) can see. See services/visibility."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import CheckConstraint, ForeignKey, Integer, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base, UTCDateTime, utcnow

MODE_ALL = "all"
MODE_ALL_EXCEPT = "all_except"
MODE_ONLY = "only"
MODES = (MODE_ALL, MODE_ALL_EXCEPT, MODE_ONLY)

SUBJECT_GUEST = "guest"


class Visibility(Base):
    """One row per subject: 'guest', or 'user:<id>'. No row means the default."""

    __tablename__ = "visibility"
    __table_args__ = (CheckConstraint("mode IN ('all', 'all_except', 'only')", name="mode"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    subject: Mapped[str] = mapped_column(String(32), unique=True)
    user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), unique=True
    )
    mode: Mapped[str] = mapped_column(String(16))
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, onupdate=utcnow)

    sources: Mapped[list[VisibilitySource]] = relationship(
        cascade="all, delete-orphan", lazy="selectin"
    )


class VisibilitySource(Base):
    __tablename__ = "visibility_sources"

    visibility_id: Mapped[int] = mapped_column(
        ForeignKey("visibility.id", ondelete="CASCADE"), primary_key=True
    )
    source_id: Mapped[int] = mapped_column(
        ForeignKey("sources.id", ondelete="CASCADE"), primary_key=True, index=True
    )
