# syntax=docker/dockerfile:1
# Build from the repo root: docker build -f importer/Dockerfile .

FROM python:3.12-slim AS base
# YTDLP_NO_LAZY_EXTRACTORS: lazy extractors would hide plugins that override an
# extractor's URL pattern (see app/services/plugins.py).
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    YTDLP_NO_LAZY_EXTRACTORS=1
RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg tzdata \
    && rm -rf /var/lib/apt/lists/*
# JavaScript runtime yt-dlp needs for full YouTube support (official image, pinned).
COPY --from=denoland/deno:bin-2.9.8 /deno /usr/local/bin/deno
WORKDIR /app
COPY importer/requirements.txt ./
RUN pip install -r requirements.txt

# Dev image: source is mounted at /src (see scripts/check.ps1).
FROM base AS dev
COPY importer/requirements-dev.txt ./
RUN pip install -r requirements-dev.txt
WORKDIR /src/importer

FROM base AS runtime
ENV DATA_DIR=/data \
    MEDIA_DIR=/media \
    SECRETS_DIR=/secrets \
    PUID=99 \
    PGID=100 \
    HOME=/tmp \
    XDG_CACHE_HOME=/data/cache
COPY VERSION ./VERSION
COPY importer/alembic.ini ./
COPY importer/migrations ./migrations
COPY importer/app ./app
COPY --chmod=755 importer/docker-entrypoint.sh /usr/local/bin/docker-entrypoint.sh
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=4)"
ENTRYPOINT ["/usr/local/bin/docker-entrypoint.sh"]
CMD ["uvicorn", "app.main:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000"]
