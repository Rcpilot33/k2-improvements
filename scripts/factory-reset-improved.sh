#!/bin/ash

set -eu

# The stock wipe can leave third-party directories behind.

MODE="${1:-}"
UDISK_ROOT=/mnt/UDISK
CREALITY="$UDISK_ROOT/creality"
CONFIG="$CREALITY/userdata/config"
COUNTER="$CONFIG/user_data_not_deleted.json"
COUNTER_BACKUP=
CLEANUP_FAILURES=0

remove_path() {
    rm -rf -- "$1"
}

record_cleanup_failure() {
    CLEANUP_FAILURES=$((CLEANUP_FAILURES + 1))
    echo "W: improved cleanup could not completely remove: $1" >&2
    echo "W: continuing so Creality's wipe.sock reset can finish recovery." >&2
}

cleanup_path() {
    if [ "$MODE" = "--dry-run" ]; then
        echo "REMOVE: $1"
    else
        echo "Removing: $1"
        # Live services can recreate logs during cleanup.
        if ! remove_path "$1" || [ -e "$1" ]; then
            record_cleanup_failure "$1"
        fi
    fi
}

# Only descend along the counter's three parent directories. Never rename
# the live file or its parents, even while Creality services are running.
cleanup_except() {
    local entry
    [ -d "$1" ] || return 0
    [ ! -L "$1" ] || exit 1
    for entry in "$1"/* "$1"/.[!.]* "$1"/..?*; do
        [ "$entry" != "$2" ] || continue
        [ -e "$entry" ] || [ -L "$entry" ] || continue
        cleanup_path "$entry"
    done
}

case "$MODE" in
    --dry-run|--run)
        ;;
    *)
        echo "usage: sh factory-reset-improved.sh --dry-run|--run" >&2
        exit 1
        ;;
esac

if [ ! -d "$UDISK_ROOT" ]; then
    echo "ERROR: $UDISK_ROOT does not exist; refusing to continue." >&2
    exit 1
fi

# Check the entire path before deleting anything. A missing counter is
# possible on a new or damaged install. Never follow a redirected path.
for parent in "$UDISK_ROOT/root" "$CREALITY" "$CREALITY/userdata" "$CONFIG"; do
    if [ -L "$parent" ] || { [ -e "$parent" ] && [ ! -d "$parent" ]; }; then
        echo "ERROR: unsafe print counter path: $parent. Aborting reset." >&2
        exit 1
    fi
done
if [ ! -e "$COUNTER" ] && [ ! -L "$COUNTER" ]; then
    echo "W: no print counter found at $COUNTER. Continuing without a backup." >&2
else
    if [ -L "$COUNTER" ] || [ ! -f "$COUNTER" ] || [ ! -s "$COUNTER" ]; then
        echo "ERROR: invalid print counter file: $COUNTER. Aborting reset." >&2
        exit 1
    fi
    echo "KEEP:   $COUNTER (lifetime print statistics)"
    if [ "$MODE" = "--dry-run" ]; then
        echo "BACKUP: $UDISK_ROOT/root/k2-print-hours.XXXXXX/user_data_not_deleted.json"
    else
        backup_dir=$(mktemp -d "$UDISK_ROOT/root/k2-print-hours.XXXXXX") || {
            echo "ERROR: cannot create print counter backup directory. Aborting reset." >&2
            exit 1
        }
        COUNTER_BACKUP="$backup_dir/user_data_not_deleted.json"
        if ! cp "$COUNTER" "$COUNTER_BACKUP" || [ ! -s "$COUNTER_BACKUP" ] ||
           ! cmp -s "$COUNTER" "$COUNTER_BACKUP" || ! sync; then
            echo "ERROR: could not verify print counter backup. Aborting reset." >&2
            exit 1
        fi
        echo "Verified print counter backup: $COUNTER_BACKUP"
    fi
fi

echo "Scanning UDISK directories ..."

# Include both ordinary and hidden top-level entries. The existence and
# directory checks discard unmatched glob patterns, files, and special nodes.
for DIR in "$UDISK_ROOT"/* "$UDISK_ROOT"/.[!.]* "$UDISK_ROOT"/..?*; do
    [ -e "$DIR" ] || continue
    [ -d "$DIR" ] || continue

    case "$DIR" in
        "$UDISK_ROOT/root"|"$UDISK_ROOT/bin")
            echo "KEEP:   $DIR"
            ;;
        "$CREALITY")
            cleanup_except "$CREALITY" "$CREALITY/userdata"
            cleanup_except "$CREALITY/userdata" "$CONFIG"
            cleanup_except "$CONFIG" "$COUNTER"
            ;;
        "$UDISK_ROOT"/*)
            cleanup_path "$DIR"
            ;;
        *)
            echo "ERROR: unexpected path outside $UDISK_ROOT: $DIR" >&2
            exit 1
            ;;
    esac
done

if [ "$MODE" = "--dry-run" ]; then
    UPDATER_STATE=/mnt/UDISK/root/.k2-improvements/installer-state/updater
    if [ -d "$UPDATER_STATE" ]; then
        echo "REMOVE: $UPDATER_STATE (installer update-tracker state)"
    fi
    echo ""
    echo "Dry run only. Nothing was removed and factory reset was not triggered."
    exit 0
fi

# /mnt/UDISK/root is intentionally preserved, but update completion records
# describe the installation being removed. Clear only that exact state folder
# so a later install is evaluated as new instead of inheriting stale results.
UPDATER_STATE=/mnt/UDISK/root/.k2-improvements/installer-state/updater
case "$UPDATER_STATE" in
    /mnt/UDISK/root/.k2-improvements/installer-state/updater)
        if [ -d "$UPDATER_STATE" ]; then
            echo "Clearing installer update-tracker state: $UPDATER_STATE"
            if ! remove_path "$UPDATER_STATE" || [ -e "$UPDATER_STATE" ]; then
                record_cleanup_failure "$UPDATER_STATE"
            fi
        fi
        ;;
    *)
        echo "ERROR: unexpected updater state path; refusing reset." >&2
        exit 1
        ;;
esac

if [ "$CLEANUP_FAILURES" -gt 0 ]; then
    echo "" >&2
    echo "============================================================" >&2
    echo "!!! IMPROVED CLEANUP INCOMPLETE !!!" >&2
    echo "============================================================" >&2
    echo "$CLEANUP_FAILURES path(s) could not be completely removed." >&2
    echo "Continuing with the confirmed Creality factory reset." >&2
    echo "Some files may remain, including active Creality logs." >&2
    echo "============================================================" >&2
fi

if [ -n "$COUNTER_BACKUP" ] && ! cmp -s "$COUNTER" "$COUNTER_BACKUP"; then
    echo "ERROR: print counter changed during cleanup. Reset request withheld." >&2
    echo "Check the original backup: $COUNTER_BACKUP" >&2
    exit 1
fi

echo ""
echo "Begin factory reset..."
if ! echo "all" | /usr/bin/nc -U /var/run/wipe.sock; then
    echo "" >&2
    echo "============================================================" >&2
    echo "!!! FACTORY RESET FAILED !!!" >&2
    echo "============================================================" >&2
    echo "Creality wipe.sock did not accept the reset request." >&2
    echo "The printer may require manual recovery or a power cycle." >&2
    echo "============================================================" >&2
    exit 1
fi
