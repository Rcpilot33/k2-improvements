#!/bin/sh
set -eu

here=$(dirname "$(readlink -f "$0")")
repo=$(readlink -f "$here/../../..")
cfg=${PRINTER_CFG_DIR:-/mnt/UDISK/printer_data/config}
extras=${KLIPPER_DIR:-/usr/share/klipper}/klippy/extras
bin=/mnt/UDISK/bin
python=${K2_PYTHON:-python3}
bridge="$here/../nozzle-camera/gcode_shell_command.py"

command -v v4l2-ctl >/dev/null || { echo 'Missing v4l2-ctl' >&2; exit 1; }
"$python" -B "$here/camera.py" device
[ -d "$extras" ] && [ -f "$cfg/printer.cfg" ] || { echo 'Klipper setup missing' >&2; exit 1; }

check_link() {
    if [ -e "$2" ] || [ -L "$2" ]; then
        [ -L "$2" ] && [ "$(readlink -f "$2")" = "$(readlink -f "$1")" ] ||
            { echo "File already in use: $2" >&2; return 1; }
    fi
}
check_link "$bridge" "$extras/k2_camera_command.py"
check_link "$here/k2_nozzle_video.py" "$extras/k2_nozzle_video.py"
check_link "$here/nozzle_camera_video.cfg" "$cfg/custom/nozzle_camera_video.cfg"
check_link "$here/camera.py" "$bin/nozzle-camera-3do.py"
check_link "$here/nozzle_camera_3do.cfg" "$cfg/custom/nozzle_camera_3do.cfg"
service=/etc/init.d/k2-nozzle-video
if [ -e "$service" ] || [ -L "$service" ]; then
    grep -Fxq '# k2-improvements: on-demand 3DO nozzle video' "$service" ||
        { echo "File already in use: $service" >&2; exit 1; }
fi
ubus list service | grep -Fxq service || { echo 'OpenWrt procd is required for 3DO video' >&2; exit 1; }
mkdir -p "$bin" "$cfg/custom"
digest=15e6720c01b10bc2f33d80e7a6feeb27bded44012f9614aa15a83b407a91c366
binary="$bin/k2-ustreamer"
if ! printf '%s  %s\n' "$digest" "$binary" | sha256sum -c - >/dev/null 2>&1; then
    url=https://raw.githubusercontent.com/Jimmy8881/k2-nozzlecam/43755a85c10f34b73084310fd50d91179d81600d/ustreamer
    curl=$(command -v curl) || curl=/opt/bin/curl
    tmp=$(mktemp "$bin/.k2-ustreamer.XXXXXX")
    trap 'rm -f "$tmp"' EXIT
    "$curl" -fLsS --connect-timeout 10 --max-time 90 --retry 2 -o "$tmp" "$url"
    printf '%s  %s\n' "$digest" "$tmp" | sha256sum -c -
    chmod 755 "$tmp"
    "$tmp" --version
    mv -f "$tmp" "$binary"
fi
chmod 755 "$binary"
"$binary" --version
# rc.common uses the init filename as the procd service name.
cp "$here/k2-nozzle-video.init" "$service"
chmod 755 "$service"
ln -sfn "$(readlink -f "$bridge")" "$extras/k2_camera_command.py"
ln -sfn "$here/k2_nozzle_video.py" "$extras/k2_nozzle_video.py"
ln -sfn "$here/nozzle_camera_video.cfg" "$cfg/custom/nozzle_camera_video.cfg"
ln -sfn "$here/camera.py" "$bin/nozzle-camera-3do.py"
ln -sfn "$here/nozzle_camera_3do.cfg" "$cfg/custom/nozzle_camera_3do.cfg"
"$python" "$repo/scripts/ensure_included.py" "$cfg/custom/main.cfg" nozzle_camera_3do.cfg
"$python" "$repo/scripts/ensure_included.py" "$cfg/custom/main.cfg" nozzle_camera_video.cfg
"$python" "$repo/scripts/ensure_included.py" "$cfg/printer.cfg" custom/main.cfg
sh "$repo/scripts/klippy_code_restart.sh"
"$python" -B "$here/configure_fluidd_layout.py"
"$python" -B "$here/fluidd_camera.py" refresh
echo 'Installed 3DO camera controls. Refresh Fluidd to see the two macro groups.'
