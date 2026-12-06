#!/bin/sh
# Container entrypoint (brief D16): fix the ownership of the config directory, apply UMASK, then
# run the command (default: parlarr serve) as PUID:PGID through setpriv. Parlarr never runs as
# root. TZ needs no work here: libc and Python read it directly (tzdata is installed).
set -eu

config_dir="${PARLARR_CONFIG_DIR:-/config}"
export HOME="$config_dir"

fail() {
    echo "parlarr-entrypoint: $*" >&2
    exit 64
}

UMASK="${UMASK:-022}"
case "$UMASK" in
    [0-7][0-7][0-7] | [0-7][0-7][0-7][0-7]) ;;
    *) fail "UMASK must be an octal mask such as 022, got '$UMASK'" ;;
esac
if [ -n "${TZ:-}" ] && [ ! -f "/usr/share/zoneinfo/$TZ" ]; then
    echo "parlarr-entrypoint: unknown TZ '$TZ'; times are shown in UTC" >&2
fi

if [ "$(id -u)" != 0 ]; then
    # Started with --user (rootless Podman, Kubernetes runAsUser): already unprivileged, and
    # the config directory must already be writable by that user.
    umask "$UMASK"
    exec "$@"
fi

PUID="${PUID:-1000}"
PGID="${PGID:-1000}"
case "$PUID" in '' | *[!0-9]*) fail "PUID must be a number, got '$PUID'" ;; esac
case "$PGID" in '' | *[!0-9]*) fail "PGID must be a number, got '$PGID'" ;; esac
if [ "$PUID" -eq 0 ] || [ "$PGID" -eq 0 ]; then
    fail "PUID and PGID must not be 0: Parlarr does not run as root"
fi

# Only files with another owner are changed (first start, a changed PUID/PGID, or a file
# created by `docker exec` as root). -h changes symlinks themselves, never their targets.
# Mounts nested under the config directory (a shared model cache, a NAS backup share) are left
# alone: their files belong to whoever owns them, not to Parlarr. -xdev alone misses bind mounts
# from the same filesystem (every Docker volume shares one), so each mount point listed in
# /proc/self/mountinfo is pruned as well (field 5, with octal escapes such as \040). find -path
# reads its operand as a glob, so [ ] * ? and \ in a mount point are escaped to match literally.
reown_config() {
    set --
    while read -r _ _ _ _ mount_point _; do
        mount_point="$(printf '%b' "$mount_point")"
        case "$mount_point" in
            "$config_dir"/*)
                pattern="$(printf '%s' "$mount_point" | sed 's/[][*?\\]/\\&/g')"
                set -- "$@" -path "$pattern" -prune -o
                ;;
        esac
    done </proc/self/mountinfo
    find "$config_dir" -xdev -ignore_readdir_race "$@" \( ! -user "$PUID" -o ! -group "$PGID" \) \
        -exec chown -h "$PUID:$PGID" {} +
}

mkdir -p "$config_dir"
reown_config || echo "parlarr-entrypoint: could not change the owner of some files in $config_dir" >&2

umask "$UMASK"
exec setpriv --reuid="$PUID" --regid="$PGID" --clear-groups --no-new-privs -- "$@"
