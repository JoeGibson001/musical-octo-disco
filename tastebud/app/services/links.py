"""Linked accounts: two users share their recipe likes so they can see which recipes
they both like. Linking needs both people: one makes a short-lived code and the other
enters it. Either side can unlink at any time.

Only recipe likes are shared. Dislikes, videos, collections and moods stay private.
The recipe queries (both-liked feed, counts, new matches) live in services/recipes.py.
"""

from __future__ import annotations

import hashlib
import secrets
from datetime import datetime, timedelta

from sqlalchemy import ColumnElement, delete, or_, select
from sqlalchemy.orm import Session

from app.db import utcnow
from app.models import LIKE, AccountLink, LinkInvite, RecipeVerdict, User

# No 0/O, 1/I/L: easy to read out or type on a phone.
CODE_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"
CODE_LENGTH = 8
INVITE_LIFETIME = timedelta(minutes=30)
MAX_LINKS = 10
BAD_CODE = "That code isn't right, or it has expired. Ask for a new one."


class LinkError(ValueError):
    pass


class LinkNotFoundError(LookupError):
    pass


def _hash(code: str) -> str:
    return hashlib.sha256(code.encode()).hexdigest()


def normalise_code(raw: str) -> str:
    """'abcd-efgh ' -> 'ABCDEFGH' (spaces and dashes don't matter)."""
    return "".join(ch for ch in raw.upper() if ch.isalnum())


def format_code(code: str) -> str:
    """'ABCDEFGH' -> 'ABCD-EFGH'."""
    half = len(code) // 2
    return f"{code[:half]}-{code[half:]}"


# --- invites -------------------------------------------------------------------------------


def create_invite(db: Session, user: User) -> tuple[str, datetime]:
    """A new code for this user (replacing any older one). Returns (code, expires_at);
    the code is only shown now, the DB keeps its hash."""
    code = "".join(secrets.choice(CODE_ALPHABET) for _ in range(CODE_LENGTH))
    expires_at = utcnow() + INVITE_LIFETIME
    db.execute(delete(LinkInvite).where(LinkInvite.user_id == user.id))
    db.add(LinkInvite(user_id=user.id, code_hash=_hash(code), expires_at=expires_at))
    db.commit()
    return format_code(code), expires_at


def active_invite(db: Session, user_id: int) -> LinkInvite | None:
    invite = db.get(LinkInvite, user_id)
    if invite is None or invite.expires_at <= utcnow():
        return None
    return invite


def cancel_invite(db: Session, user_id: int) -> None:
    db.execute(delete(LinkInvite).where(LinkInvite.user_id == user_id))
    db.commit()


def redeem(db: Session, user: User, raw_code: str) -> tuple[AccountLink, User]:
    """Link this user with whoever made the code. The code works once."""
    code = normalise_code(raw_code)
    if len(code) != CODE_LENGTH:
        raise LinkError(BAD_CODE)
    invite = db.scalar(select(LinkInvite).where(LinkInvite.code_hash == _hash(code)))
    if invite is None or invite.expires_at <= utcnow():
        raise LinkError(BAD_CODE)
    if invite.user_id == user.id:
        raise LinkError("That's your own code. The other person enters it on their phone.")
    other = db.get(User, invite.user_id)
    if other is None or not other.is_active:
        raise LinkError(BAD_CODE)
    if find_link(db, user.id, other.id) is not None:
        raise LinkError(f"You're already linked with {other.username}.")
    if len(partner_ids(db, user.id)) >= MAX_LINKS or len(partner_ids(db, other.id)) >= MAX_LINKS:
        raise LinkError(f"An account can be linked with at most {MAX_LINKS} others.")
    low, high = sorted((user.id, other.id))
    link = AccountLink(user_a_id=low, user_b_id=high)
    db.add(link)
    db.delete(invite)
    db.commit()
    return link, other


# --- links -------------------------------------------------------------------------------


def _mine(user_id: int) -> ColumnElement[bool]:
    return or_(AccountLink.user_a_id == user_id, AccountLink.user_b_id == user_id)


def partner_of(link: AccountLink, user_id: int) -> int:
    return link.user_b_id if link.user_a_id == user_id else link.user_a_id


def find_link(db: Session, user_id: int, partner_id: int) -> AccountLink | None:
    low, high = sorted((user_id, partner_id))
    return db.scalar(
        select(AccountLink).where(AccountLink.user_a_id == low, AccountLink.user_b_id == high)
    )


def get_partner(db: Session, user_id: int, partner_id: int) -> tuple[AccountLink, User]:
    """The link and the other user, or LinkNotFoundError if you aren't linked."""
    link = find_link(db, user_id, partner_id) if user_id != partner_id else None
    partner = db.get(User, partner_id) if link else None
    if link is None or partner is None or not partner.is_active:
        raise LinkNotFoundError
    return link, partner


def partner_ids(db: Session, user_id: int) -> list[int]:
    links = db.scalars(select(AccountLink).where(_mine(user_id)))
    return [partner_of(link, user_id) for link in links]


def linked(db: Session, user_id: int) -> list[tuple[AccountLink, User]]:
    """Your links and the other users (active ones), oldest link first."""
    result = []
    for link in db.scalars(select(AccountLink).where(_mine(user_id)).order_by(AccountLink.id)):
        partner = db.get(User, partner_of(link, user_id))
        if partner is not None and partner.is_active:
            result.append((link, partner))
    return result


def unlink(db: Session, user_id: int, partner_id: int) -> None:
    link = find_link(db, user_id, partner_id)
    if link is None:
        raise LinkNotFoundError
    db.delete(link)
    db.commit()


def seen_at(link: AccountLink, user_id: int) -> datetime:
    return link.a_seen_at if link.user_a_id == user_id else link.b_seen_at


def mark_seen(db: Session, user_id: int) -> None:
    """You've seen your new matches (on every link)."""
    now = utcnow()
    for link in db.scalars(select(AccountLink).where(_mine(user_id))):
        if link.user_a_id == user_id:
            link.a_seen_at = now
        else:
            link.b_seen_at = now
    db.commit()


def matches_for(db: Session, user_id: int, recipe_id: int) -> list[User]:
    """Linked users who also like this recipe (checked right after you like it)."""
    ids = partner_ids(db, user_id)
    if not ids:
        return []
    likers = db.scalars(
        select(RecipeVerdict.user_id).where(
            RecipeVerdict.recipe_id == recipe_id,
            RecipeVerdict.value == LIKE,
            RecipeVerdict.user_id.in_(ids),
        )
    )
    users = [db.get(User, uid) for uid in likers]
    return sorted((u for u in users if u is not None and u.is_active), key=lambda u: u.username)
