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
from app.models.visibility import (
    MODE_ALL,
    MODE_ALL_EXCEPT,
    MODE_ONLY,
    MODES,
    SUBJECT_GUEST,
    Visibility,
    VisibilitySource,
)

__all__ = [
    "MODES",
    "MODE_ALL",
    "MODE_ALL_EXCEPT",
    "MODE_ONLY",
    "ROLES",
    "ROLE_ADMIN",
    "ROLE_USER",
    "SUBJECT_GUEST",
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
    "Visibility",
    "VisibilitySource",
    "video_tags",
]
