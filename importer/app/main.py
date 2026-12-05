"""App factory. Run with: uvicorn app.main:create_app --factory"""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from sqlalchemy.orm import sessionmaker

from app.config import Settings
from app.db import create_db_engine, run_migrations
from app.routers import api, health

log = logging.getLogger(__name__)


def _configure_logging() -> None:
    if not logging.getLogger().handlers:
        logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings.from_env()
    _configure_logging()

    engine = create_db_engine(settings.database_url)
    session_factory = sessionmaker(engine, expire_on_commit=False)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        for path in (settings.data_dir, settings.plugin_dir, *settings.media_subdirs):
            path.mkdir(parents=True, exist_ok=True)
        run_migrations(settings.database_url)
        if not settings.api_token:
            log.warning("IMPORTER_API_TOKEN is not set, so the importer API rejects every call.")
        log.info("Tastebud importer %s started", settings.version)
        yield
        engine.dispose()

    app = FastAPI(
        title="Tastebud importer",
        version=settings.version,
        lifespan=lifespan,
        docs_url="/api/docs",
        redoc_url=None,
        openapi_url="/api/openapi.json",
    )
    app.state.settings = settings
    app.state.engine = engine
    app.state.sessionmaker = session_factory

    app.include_router(health.router)
    app.include_router(api.router)
    return app
