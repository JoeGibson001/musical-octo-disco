#!/bin/sh
# Runs the importer as PUID:PGID so files on Unraid shares get the right owner.
set -eu

PUID="${PUID:-99}"
PGID="${PGID:-100}"
UMASK="${UMASK:-002}"

# Unraid: let the users group (SMB users) change what Tastebud writes, when the umask
# allows it (e.g. 002 or 000). Owner-only secrets (initial admin password) stay private.
group_writable() {
    case "$UMASK" in *0[0-7]) return 0 ;; esac
    return 1
}
open_up() {
    find "$@" -name initial-admin-password.txt -prune -o ! -perm -g+w -exec chmod g+rwX {} + \
        2>/dev/null || true
}

if [ "$(id -u)" = "0" ]; then
    mkdir -p "$DATA_DIR" "$SECRETS_DIR"
    if [ -n "${EXTRA_PIP_PACKAGES:-}" ]; then
        # yt-dlp plugins from PyPI, installed through the network guard (proxy, DNS over
        # HTTPS). A failure is shown in Admin and never stops the importer starting.
        python -m app.pip_extra || echo "EXTRA_PIP_PACKAGES: install failed; starting anyway." >&2
    fi
    chown -R "$PUID:$PGID" "$DATA_DIR" "$SECRETS_DIR"
    # Media can be large, so only fix ownership of the top-level folders.
    for dir in "$MEDIA_DIR" "$MEDIA_DIR/videos" "$MEDIA_DIR/thumbs" "$MEDIA_DIR/metadata" "$MEDIA_DIR/avatars"; do
        mkdir -p "$dir"
        chown "$PUID:$PGID" "$dir"
    done
    if group_writable; then
        open_up "$DATA_DIR"
        # Media can be large: fix files written before this setting once, then only
        # the top-level folders (new files follow the umask).
        if [ ! -e "$DATA_DIR/.media-group-writable" ]; then
            open_up "$MEDIA_DIR" && touch "$DATA_DIR/.media-group-writable"
        else
            open_up "$MEDIA_DIR" -maxdepth 1
        fi
    fi
    umask "$UMASK"
    exec setpriv --reuid="$PUID" --regid="$PGID" --clear-groups -- "$@"
fi

if [ -n "${EXTRA_PIP_PACKAGES:-}" ]; then
    echo "EXTRA_PIP_PACKAGES needs the container to start as root; skipping it." >&2
fi
umask "$UMASK"
exec "$@"
