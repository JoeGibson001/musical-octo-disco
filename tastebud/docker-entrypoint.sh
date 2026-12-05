#!/bin/sh
# Runs the app as PUID:PGID so files on Unraid shares get the right owner.
set -eu

PUID="${PUID:-99}"
PGID="${PGID:-100}"

if [ "$(id -u)" = "0" ]; then
    mkdir -p "$DATA_DIR" "$SECRETS_DIR"
    chown -R "$PUID:$PGID" "$DATA_DIR" "$SECRETS_DIR"
    exec setpriv --reuid="$PUID" --regid="$PGID" --clear-groups -- "$@"
fi

exec "$@"
