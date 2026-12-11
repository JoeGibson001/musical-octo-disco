"""App factory. Run with: uvicorn app.main:create_app --factory"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, Response
from fastapi.staticfiles import StaticFiles
from sqlalchemy.orm import sessionmaker

from app.config import Settings
from app.db import create_db_engine, run_migrations
from app.generated_secrets import with_generated_secrets
from app.routers import (
    admin,
    admin_catalogue,
    admin_picks,
    api_v1,
    experiments,
    health,
    internal,
    library,
    links,
    media,
    picks,
    recipes,
    requests,
    stats,
    web,
)
from app.services import auth, date_ideas, jellyfin_source, ranking, users
from app.services.importer_client import ImporterClient

log = logging.getLogger(__name__)

CONTENT_SECURITY_POLICY = "; ".join(
    [
        "default-src 'self'",
        "img-src 'self' data: blob:",
        "media-src 'self' blob:",
        "script-src 'self'",
        "style-src 'self'",
        "connect-src 'self'",
        "frame-ancestors 'none'",
        "base-uri 'self'",
        "form-action 'self'",
    ]
)

# FastAPI's docs page loads Swagger UI from a CDN, so it gets no CSP.
_NO_CSP_PATHS = ("/api/docs",)

# Popularity depends on age, so it's recomputed regularly as well as on change.
POPULARITY_REFRESH_SECONDS = 3600


def _configure_logging() -> None:
    if not logging.getLogger().handlers:
        logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = with_generated_secrets(settings or Settings.from_env())
    _configure_logging()

    engine = create_db_engine(settings.database_url)
    session_factory = sessionmaker(engine, expire_on_commit=False)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        settings.data_dir.mkdir(parents=True, exist_ok=True)
        run_migrations(settings.database_url)
        with session_factory() as db:
            users.ensure_initial_admin(db, settings)
            auth.prune(db, settings)
            jellyfin_source.ensure_source(db, settings)

        def refresh() -> None:
            with session_factory() as db:
                ranking.recompute_popularity(db)
                ranking.recompute_recipe_popularity(db)
                auth.prune(db, settings)
            with session_factory() as db:
                try:
                    date_ideas.weekly(db, app.state.importer)
                except Exception:
                    log.exception("Date idea refresh failed")
                source = jellyfin_source.ensure_source(db, settings)
                if source is not None:
                    try:
                        jellyfin_source.ensure_watch(app.state.importer, source)
                    except Exception:
                        log.warning("Couldn't set up the daily Jellyfin sync yet.")

        async def refresher() -> None:
            if not settings.refresh_on_start:
                await asyncio.sleep(POPULARITY_REFRESH_SECONDS)
            while True:
                try:
                    await asyncio.to_thread(refresh)
                except Exception:
                    log.exception("Popularity refresh failed")
                await asyncio.sleep(POPULARITY_REFRESH_SECONDS)

        task = asyncio.create_task(refresher())
        log.info("Tastebud %s started", settings.version)
        yield
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task
        engine.dispose()

    app = FastAPI(
        title="Tastebud",
        version=settings.version,
        lifespan=lifespan,
        docs_url="/api/docs",
        redoc_url=None,
        openapi_url="/api/openapi.json",
    )
    app.state.settings = settings
    app.state.engine = engine
    app.state.sessionmaker = session_factory
    app.state.importer = ImporterClient(settings.importer_url, settings.importer_api_token)

    @app.middleware("http")
    async def security_headers(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("Referrer-Policy", "same-origin")
        response.headers.setdefault("X-Frame-Options", "DENY")
        if request.url.path.startswith("/static/"):
            # Revalidate every time (a cheap 304 via ETag) so a new release is
            # picked up at once; the service worker covers offline use.
            response.headers.setdefault("Cache-Control", "no-cache")
        if not request.url.path.startswith(_NO_CSP_PATHS):
            response.headers.setdefault("Content-Security-Policy", CONTENT_SECURITY_POLICY)
        return response

    app.include_router(health.router)
    app.include_router(api_v1.router)
    app.include_router(library.router)
    app.include_router(recipes.router)
    app.include_router(links.router)
    app.include_router(picks.router)
    app.include_router(stats.router)
    app.include_router(experiments.router)
    app.include_router(requests.router)
    app.include_router(admin.router)
    app.include_router(admin_picks.router)
    app.include_router(admin_catalogue.router)
    app.include_router(internal.router, include_in_schema=False)
    app.include_router(media.router)
    app.include_router(web.router)
    app.mount("/static", StaticFiles(directory=web.STATIC_DIR), name="static")
    return app
