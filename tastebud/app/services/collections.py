"""Collections. Every user has two built-in ones:

- Liked: every like is added automatically, and removing the like removes it.
  It can't be edited by hand, renamed or deleted.
- Favourites: hand-picked; can't be renamed or deleted.

Custom collections (CRUD) arrive in Phase 5.
"""

from __future__ import annotations

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.models import (
    COLLECTION_FAVOURITES,
    COLLECTION_LIKED,
    Collection,
    CollectionItem,
)

BUILTINS = ((COLLECTION_LIKED, "Liked"), (COLLECTION_FAVOURITES, "Favourites"))


def ensure_builtin(db: Session, user_id: int) -> dict[str, Collection]:
    """Create Liked and Favourites if missing. No commit."""
    existing = {
        c.kind: c
        for c in db.scalars(
            select(Collection).where(
                Collection.user_id == user_id,
                Collection.kind.in_([kind for kind, _ in BUILTINS]),
            )
        )
    }
    for order, (kind, name) in enumerate(BUILTINS):
        if kind not in existing:
            collection = Collection(user_id=user_id, name=name, kind=kind, sort_order=order)
            db.add(collection)
            existing[kind] = collection
    db.flush()
    return existing


def liked_collection(db: Session, user_id: int) -> Collection:
    return ensure_builtin(db, user_id)[COLLECTION_LIKED]


def add_item(db: Session, collection: Collection, video_id: int) -> bool:
    """Add a video (no-op if it's there). No commit. True if added."""
    if db.get(CollectionItem, (collection.id, video_id)) is not None:
        return False
    db.add(CollectionItem(collection_id=collection.id, video_id=video_id))
    db.flush()
    return True


def remove_item(db: Session, collection: Collection, video_id: int) -> None:
    db.execute(
        delete(CollectionItem).where(
            CollectionItem.collection_id == collection.id, CollectionItem.video_id == video_id
        )
    )
