"""Internal API for the importer: /internal. Bearer token (IMPORTER_TOKEN) only.

SWAG must not route /internal; it is for the compose network.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends

from app.deps import require_importer_token

router = APIRouter(
    prefix="/internal", tags=["internal"], dependencies=[Depends(require_importer_token)]
)


@router.get("/ping")
def ping() -> dict[str, str]:
    """Lets the importer check that it can reach tastebud and its token works."""
    return {"status": "ok"}
