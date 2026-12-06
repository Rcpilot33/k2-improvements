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
mkdir -p "$bin" "$cfg/custom"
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
echo 'Installed 3DO camera controls. Refresh Fluidd to see the two macro groups.'
