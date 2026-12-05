"""App factory. Run with: uvicorn app.main:create_app --factory"""

from __future__ import annotations

import logging
import os
import signal
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from urllib.parse import urlsplit

from fastapi import FastAPI
from sqlalchemy.orm import sessionmaker

from app.config import Settings
from app.db import create_db_engine, run_migrations
from app.generated_secrets import with_generated_secrets
from app.routers import api, health
from app.services import netguard, plugins
from app.services.jobs import JobRunner
from app.services.schedule import Scheduler
from app.services.tastebud_client import TastebudClient

log = logging.getLogger(__name__)


def _exit_process() -> None:
    """Stop gracefully; Docker's restart policy (unless-stopped) starts the importer again."""
    os.kill(os.getpid(), signal.SIGTERM)


def _configure_logging() -> None:
    if not logging.getLogger().handlers:
        logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = with_generated_secrets(settings or Settings.from_env())
    _configure_logging()

    if settings.network_guard:
        # Before anything opens a connection. Bad PROXY_URL / DOH_URLS stop the start.
        netguard.install(
            settings.proxy_url,
            settings.doh_urls,
            no_proxy=[
                "tastebud",
                "tastebud-importer",
                urlsplit(settings.tastebud_url).hostname or "",
            ],
        )

    engine = create_db_engine(settings.database_url)
    session_factory = sessionmaker(engine, expire_on_commit=False)

    client = TastebudClient(settings.tastebud_url, settings.tastebud_token)
    runner = JobRunner(
        session_factory,
        settings,
        client,
        on_restart=_exit_process if settings.start_worker else None,
    )
    scheduler = Scheduler(session_factory, settings, runner.submit)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        for path in (settings.data_dir, settings.plugin_dir, *settings.media_subdirs):
            path.mkdir(parents=True, exist_ok=True)
        if settings.load_plugins:
            app.state.plugin_report = plugins.load(settings)
        run_migrations(settings.database_url)
        if settings.start_worker:
            app.state.runner.start()
        if settings.start_scheduler:
            app.state.scheduler.start()
        log.info("Tastebud importer %s started", settings.version)
        yield
        app.state.scheduler.stop()
        app.state.runner.stop()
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
    app.state.tastebud = client
    app.state.runner = runner
    app.state.scheduler = scheduler
    app.state.plugin_report = plugins.LoadReport()

    app.include_router(health.router)
    app.include_router(api.router)
    return app
