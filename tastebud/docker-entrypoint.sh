#!/bin/sh
# Runs the app as PUID:PGID so files on Unraid shares get the right owner.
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
    chown -R "$PUID:$PGID" "$DATA_DIR" "$SECRETS_DIR"
    if group_writable; then open_up "$DATA_DIR"; fi
    umask "$UMASK"
    exec setpriv --reuid="$PUID" --regid="$PGID" --clear-groups -- "$@"
fi

umask "$UMASK"
exec "$@"
