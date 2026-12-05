# Tastebud

A self-hosted, mobile-first web app for watching vertical videos (mainly recipes) and judging them with swipes. See `CLAUDE.md` for the full design and build plan.

This README grows as phases land. Unraid deployment, SWAG and yt-dlp update steps arrive in Phase 8.

## Services

| Service | What it does |
|---|---|
| `tastebud` | Web app, API and admin menu. Published on `TASTEBUD_PORT` (default 8000). |
| `tastebud-importer` | Downloads videos with yt-dlp. Only reachable from `tastebud` over the compose network. |

## Running locally (Windows, Docker Desktop)

1. Copy `.env.example` to `.env`. Remove or comment out the three `*_PATH` lines so Docker volumes are used, set `ADMIN_PASSWORD` (12+ characters), fill in both tokens, and set `COOKIE_SECURE=false` if you will use plain http.
2. Build and start:

   ```powershell
   docker compose build; docker compose up -d
   ```

3. Open http://localhost:8000 and log in with `ADMIN_USERNAME` / `ADMIN_PASSWORD`. The admin is only created on the very first start, when there are no users.

Health checks: `http://localhost:8000/health` for tastebud. The importer's is checked by Docker (`docker compose ps`).

API docs: http://localhost:8000/api/docs

## Checks

No local Python is needed. This builds a dev image per service and runs `ruff format`, `ruff check` and `pytest` inside it:

```powershell
.\scripts\check.ps1
```

Live tests that hit real websites are marked `live` and skipped by default:

```powershell
.\scripts\check.ps1 importer -PytestArgs "-m live"
```

## Database migrations

Each service runs its migrations on start. To make a new one after changing models:

```powershell
docker run --rm -v "${PWD}:/src" -w /src/tastebud -e DATA_DIR=/tmp tastebud-dev sh -c "alembic upgrade head && alembic revision --autogenerate -m 'describe change'"
```
