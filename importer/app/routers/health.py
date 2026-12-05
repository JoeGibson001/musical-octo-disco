"""Health check for Docker and monitoring. No token needed; reveals no secrets."""

from __future__ import annotations

import logging

from fastapi import APIRouter
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app.deps import DbDep, SettingsDep

log = logging.getLogger(__name__)

router = APIRouter(tags=["health"])


@router.get("/health")
def health(db: DbDep, settings: SettingsDep) -> JSONResponse:
    try:
        db.execute(text("SELECT 1"))
        db_ok = True
    except SQLAlchemyError:
        log.exception("Health check could not reach the database")
        db_ok = False
    body = {
        "status": "ok" if db_ok else "error",
        "service": "tastebud-importer",
        "version": settings.version,
        "database": "ok" if db_ok else "error",
    }
    return JSONResponse(body, status_code=200 if db_ok else 503)
