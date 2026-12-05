# Changelog

All notable changes to Tastebud. Versions follow `VERSION` (semantic versioning).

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
