"""Linked accounts: /api/v1/links (logged-in users). Two linked users see which recipes
they both like. One makes a code, the other enters it; either can unlink."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Response, status

from app.deps import DbDep, UserDep, csrf_protect
from app.models import AccountLink, User
from app.schemas.links import InviteOut, LinkIn, LinkOut, LinksOut
from app.services import links, recipes, visibility

router = APIRouter(prefix="/api/v1/links", tags=["links"], dependencies=[Depends(csrf_protect)])


def _out(db: DbDep, user: User, link: AccountLink, partner: User) -> LinkOut:
    stats = recipes.link_stats(db, user, partner.id, visibility.rule_for(db, user))
    return LinkOut(
        user_id=partner.id,
        username=partner.username,
        linked_at=link.created_at,
        you_like=stats.you_like,
        they_like=stats.they_like,
        both_like=stats.both_like,
        to_try=stats.to_try,
    )


@router.get("", response_model=LinksOut)
def list_links(user: UserDep, db: DbDep) -> LinksOut:
    """Your linked accounts with how your recipe likes compare."""
    invite = links.active_invite(db, user.id)
    return LinksOut(
        links=[_out(db, user, link, partner) for link, partner in links.linked(db, user.id)],
        invite_expires_at=invite.expires_at if invite else None,
        max_links=links.MAX_LINKS,
    )


@router.post("/invite", response_model=InviteOut)
def create_invite(user: UserDep, db: DbDep) -> InviteOut:
    """A new code for someone else to enter (30 minutes, works once). Replaces any older
    code of yours."""
    code, expires_at = links.create_invite(db, user)
    return InviteOut(code=code, expires_at=expires_at)


@router.delete("/invite", status_code=status.HTTP_204_NO_CONTENT)
def cancel_invite(user: UserDep, db: DbDep) -> Response:
    links.cancel_invite(db, user.id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("", response_model=LinkOut, status_code=status.HTTP_201_CREATED)
def link_account(body: LinkIn, user: UserDep, db: DbDep) -> LinkOut:
    """Enter someone's code to link with them."""
    try:
        link, partner = links.redeem(db, user, body.code)
    except links.LinkError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from None
    # Matches from before the link aren't "new" (both sides' seen time starts now):
    # they're in the both-like list.
    return _out(db, user, link, partner)


@router.delete("/{user_id}", status_code=status.HTTP_204_NO_CONTENT)
def unlink(user_id: int, user: UserDep, db: DbDep) -> Response:
    try:
        links.unlink(db, user.id, user_id)
    except links.LinkNotFoundError:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not linked.") from None
    return Response(status_code=status.HTTP_204_NO_CONTENT)
