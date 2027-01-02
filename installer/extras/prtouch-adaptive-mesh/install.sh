#!/bin/sh
# Direct install and update/OTA repair use the same model and source checks.
set -eu
here=$(dirname "$(readlink -f "$0")")
root=$(readlink -f "$here/../../..")
model=$(get_sn_mac.sh model)
case "$model" in
    F008|F012) ;;
    *) echo 'E: This installer branch supports K2 Plus and Pro only.'; exit 1 ;;
esac
. "$root/installer/detect/printer_fw.sh"
case "$model:$(detect_installed_firmware)" in
    F012:1.1.8.9|F012:1.1.8.16)
        [ "$(get_sn_mac.sh board)" = CR0CN200400C10 ] || {
            echo 'E: Cannot verify K2 Pro hardware profile.' >&2
            exit 1
        } ;;
esac
"${K2_PYTHON:-python3}" -B "$here/configure.py" "$model" \
    "${PRINTER_CFG_DIR:-$HOME/printer_data/config}" "${KLIPPER_DIR:-$HOME/klipper}" \
    "${K2_ADAPTIVE_OTA:-0}"
sh "$root/scripts/klippy_code_restart.sh"
"${K2_PYTHON:-python3}" -B "$here/configure_fluidd_layout.py"
echo 'I: Refresh Fluidd to see the PR Touch Mesh buttons. Change modes between prints.'
