#!/bin/sh
# Runs the importer as PUID:PGID so files on Unraid shares get the right owner.
set -eu

PUID="${PUID:-99}"
PGID="${PGID:-100}"

if [ "$(id -u)" = "0" ]; then
    mkdir -p "$DATA_DIR" "$SECRETS_DIR"
    if [ -n "${EXTRA_PIP_PACKAGES:-}" ]; then
        # yt-dlp plugins from PyPI, installed through the network guard (proxy, DNS over
        # HTTPS). A failure is shown in Admin and never stops the importer starting.
        python -m app.pip_extra || echo "EXTRA_PIP_PACKAGES: install failed; starting anyway." >&2
    fi
    chown -R "$PUID:$PGID" "$DATA_DIR" "$SECRETS_DIR"
    # Media can be large, so only fix ownership of the top-level folders.
    for dir in "$MEDIA_DIR" "$MEDIA_DIR/videos" "$MEDIA_DIR/thumbs" "$MEDIA_DIR/metadata"; do
        mkdir -p "$dir"
        chown "$PUID:$PGID" "$dir"
    done
    exec setpriv --reuid="$PUID" --regid="$PGID" --clear-groups -- "$@"
fi

if [ -n "${EXTRA_PIP_PACKAGES:-}" ]; then
    echo "EXTRA_PIP_PACKAGES needs the container to start as root; skipping it." >&2
fi
exec "$@"
