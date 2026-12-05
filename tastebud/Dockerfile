# syntax=docker/dockerfile:1
# Build from the repo root: docker build -f tastebud/Dockerfile .

FROM python:3.12-slim AS base
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1
RUN apt-get update \
    && apt-get install -y --no-install-recommends tzdata \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY tastebud/requirements.txt ./
RUN pip install -r requirements.txt

# Dev image: source is mounted at /src (see scripts/check.ps1).
FROM base AS dev
COPY tastebud/requirements-dev.txt ./
RUN pip install -r requirements-dev.txt
WORKDIR /src/tastebud

FROM base AS runtime
ENV DATA_DIR=/data \
    MEDIA_DIR=/media \
    SECRETS_DIR=/secrets \
    PUID=99 \
    PGID=100 \
    HOME=/tmp
COPY VERSION ./VERSION
COPY tastebud/alembic.ini ./
COPY tastebud/migrations ./migrations
COPY tastebud/app ./app
COPY tastebud/static ./static
COPY --chmod=755 tastebud/docker-entrypoint.sh /usr/local/bin/docker-entrypoint.sh
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=4)"
ENTRYPOINT ["/usr/local/bin/docker-entrypoint.sh"]
CMD ["uvicorn", "app.main:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers"]
