"""Database models. Import from here so every table is registered."""

from app.models.media import (
    VIDEO_HIDDEN,
    VIDEO_MISSING,
    VIDEO_READY,
    VIDEO_STATUSES,
    Creator,
    Source,
    Tag,
    Video,
    VideoMetrics,
    video_tags,
)
from app.models.user import ROLE_ADMIN, ROLE_USER, ROLES, LoginFailure, User, UserSession

__all__ = [
    "ROLES",
    "ROLE_ADMIN",
    "ROLE_USER",
    "VIDEO_HIDDEN",
    "VIDEO_MISSING",
    "VIDEO_READY",
    "VIDEO_STATUSES",
    "Creator",
    "LoginFailure",
    "Source",
    "Tag",
    "User",
    "UserSession",
    "Video",
    "VideoMetrics",
    "video_tags",
]
