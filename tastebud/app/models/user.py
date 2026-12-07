"""Users, login sessions and failed login attempts."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import Boolean, CheckConstraint, ForeignKey, Integer, String, false
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base, UTCDateTime, utcnow

ROLE_SUPER_ADMIN = "superadmin"  # sees and manages everything
ROLE_ADMIN = "admin"  # the admin page, limited to the sources (and videos) they can see
ROLE_REQUESTER = "requester"  # a user who can also import videos and manage watches
ROLE_USER = "user"
ROLES = (ROLE_SUPER_ADMIN, ROLE_ADMIN, ROLE_REQUESTER, ROLE_USER)
ADMIN_ROLES = (ROLE_SUPER_ADMIN, ROLE_ADMIN)


class User(Base):
    __tablename__ = "users"
    __table_args__ = (
        CheckConstraint("role IN ('superadmin', 'admin', 'requester', 'user')", name="role"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    username: Mapped[str] = mapped_column(String(32), unique=True)
    password_hash: Mapped[str] = mapped_column(String(255))
    role: Mapped[str] = mapped_column(String(16), default=ROLE_USER)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    last_login_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    # An admin turned on experimental features (CLAUDE.md section 19) for this account.
    experimental: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())

    @property
    def is_super_admin(self) -> bool:
        """Super admins see and manage everything, whatever their own visibility."""
        return self.role == ROLE_SUPER_ADMIN

    @property
    def is_admin(self) -> bool:
        """Either tier of admin: can open the admin page."""
        return self.role in ADMIN_ROLES

    @property
    def can_request(self) -> bool:
        """Requesters and admins can import videos and manage watches."""
        return self.role in (*ADMIN_ROLES, ROLE_REQUESTER)


class UserSession(Base):
    """A login. The cookie holds a random token; only its SHA-256 is stored here."""

    __tablename__ = "sessions"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    csrf_token: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    last_seen_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    expires_at: Mapped[datetime] = mapped_column(UTCDateTime, index=True)
    ip: Mapped[str | None] = mapped_column(String(64))
    user_agent: Mapped[str | None] = mapped_column(String(255))

    user: Mapped[User] = relationship(lazy="joined")


class LoginFailure(Base):
    """One failed login, used for rate limiting by account and by IP."""

    __tablename__ = "login_failures"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    username: Mapped[str] = mapped_column(String(64), index=True)
    ip: Mapped[str] = mapped_column(String(64), index=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, index=True)
