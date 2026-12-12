#!/bin/ash
set -e

SCRIPT_DIR=$(cd "$(dirname "$0")" && pwd)

# Parse arguments
SKIP_CAM=0
ARCHIVE=""
while [ "$#" -gt 0 ]; do
    case "$1" in
        --nocam) SKIP_CAM=1 ;;
        --archive)
            [ "$#" -ge 2 ] || { echo 'E: --archive requires a local fluidd.zip path'; exit 1; }
            ARCHIVE=$(readlink -f "$2")
            [ -f "$ARCHIVE" ] || { echo 'E: test archive does not exist'; exit 1; }
            shift
            ;;
        *) echo "E: unknown Fluidd option: $1"; exit 1 ;;
    esac
    shift
done

# DEPENDS: moonraker
if [ ! -f /mnt/UDISK/root/printer_data/config/moonraker.conf ]; then
    echo "E: you must have updated moonraker first!"
    exit 1
fi

cd "$HOME"

# MUST have Entware installed
if [ ! -f /opt/bin/opkg ]; then
    echo "E: you must have entware installed!"
    exit 1
fi

# handle entware being installed in the current login
if [ -f /etc/profile.d/entware.sh ]; then
    echo ${PATH} | grep -q /opt || . /etc/profile.d/entware.sh
fi

if ! command -v unzip > /dev/null; then
    opkg install unzip
fi

STAGING=$(mktemp -d "$HOME/fluidd-stage.XXXXXX")
DOWNLOAD=$(mktemp -d "$HOME/fluidd-download.XXXXXX")
trap 'rm -rf "$STAGING" "$DOWNLOAD"' EXIT
set -- "$STAGING"
if [ -z "$ARCHIVE" ]; then
    ARCHIVE="$DOWNLOAD/fluidd.zip"
    python3 "$SCRIPT_DIR/download_build.py" "$ARCHIVE"
else
    set -- "$@" --local-archive
fi
if [ "$SKIP_CAM" = 1 ]; then
    set -- "$@" --nocam
fi
python3 "$SCRIPT_DIR/prepare_bundle.py" "$ARCHIVE" "$STAGING"
python3 "$SCRIPT_DIR/activate.py" "$@"
