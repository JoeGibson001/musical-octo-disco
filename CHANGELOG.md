# Changelog

All notable changes to Tastebud. Versions follow `VERSION` (semantic versioning).

## 0.1.2 - 5 Dec 2026

Phase 2: Importer.

- Sources with base URL and creator / tag URL suffixes; YouTube is seeded. Watch URLs are built from the suffixes.
- One-off imports of a video, channel or playlist (`POST /api/import` on the importer, `POST /api/v1/admin/import` for admins), run one at a time by a background worker with a job history and log.
- Downloads are H.264 + AAC MP4 (shorter side up to 1080, so vertical videos stay full HD), remuxed with faststart, or transcoded only when needed. Thumbnails are saved as JPEG.
- Full yt-dlp metadata saved to `/media/metadata/<platform>/<id>.json` with a `tastebud` block (job, import time, metric refreshes). Expiring auto-caption URLs are reduced to their language codes.
- New content only: a download archive plus the importer DB, so nothing is fetched twice and deleted videos are not fetched again. Later runs refresh metrics for videos already imported.
- Videos, creators, tags and metric history are registered with tastebud through `/internal/videos` and `/internal/metrics`; failed registrations are retried on the next job.
- A rate-limit error (HTTP 429) stops the job; an out-of-date yt-dlp is logged with a clear hint.
- Deno added to the importer image for full YouTube format support.
## 0.1.1 - 5 Dec 2026

- Unraid deployment: `deploy/unraid/docker-compose.yml` builds from GitHub, publishes on port 5001 to match SWAG's `tb.subdomain.conf`, and trusts SWAG's forwarded client IP.
- Service tokens are generated on first start into a shared `/secrets` folder; the first admin's password is generated into `initial-admin-password.txt` when `ADMIN_PASSWORD` is empty. No secrets need typing in.
- `/internal` returns 404 for anything that came through a reverse proxy.
- Logo pack icons added (favicon, app icons, login page).

## 0.1.0 - 5 Dec 2026

Phase 1: Foundation.

- Two services, `tastebud` (web app) and `tastebud-importer`, each with a Dockerfile, plus `docker-compose.yml` and `.env.example`. Containers run as `PUID` / `PGID`.
- SQLite databases in WAL mode with Alembic migrations, run automatically on start.
- Users with `admin` and `user` roles. Passwords hashed with argon2, minimum 12 characters.
- First admin created from `ADMIN_USERNAME` / `ADMIN_PASSWORD` when there are no users.
- Login, logout and change password. Long-lived server-side sessions (365 days, extended on use) in HttpOnly, SameSite cookies, with CSRF protection on writes.
- Login rate limiting: 5 failures per 15 minutes per account and per IP.
- Admin API to list, create and edit users (role, enable or disable, reset password). There is always at least one active admin.
- `/internal` API on tastebud and `/api` on the importer, each behind its own bearer token.
- Health checks on both services (`/health`), used by Docker.
- Minimal login page; the player arrives in Phase 3.
- `scripts/check.ps1` runs ruff and pytest for both services inside Docker.
