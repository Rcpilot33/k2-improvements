#!/bin/ash
set -e

SCRIPT_DIR=$(readlink -f $(dirname ${0}))

model=$(get_sn_mac.sh model)
case "$model" in
    F008) screw_config=screws_tilt_adjust.cfg ;;
    F021) screw_config=screws_tilt_adjust_standard.cfg ;;
    F012) screw_config=screws_tilt_adjust_pro.cfg ;;
    *) echo "E: no bed screw profile for printer model '${model}'" >&2; exit 1 ;;
esac

target="$HOME/printer_data/config/custom/screws_tilt_adjust.cfg"
# A managed link already follows the updated profile. Also accept a detached
# copy of either previous F021 profile, but stop before replacing local edits.
if [ "$model" = F021 ] && [ -e "$target" ] && ! cmp -s "$target" "$SCRIPT_DIR/$screw_config"; then
    standard_v1=16c580a7655ff1713bc45ef736ee05349c60148b63286da9ad55074f59bc9b68
    standard_v2=5fdb4cba62195499ad1696475578435963bfa72d554b585ce09c2edf0f06742f
    digest=
    if [ -f "$target" ]; then digest=$(sha256sum "$target" | awk '{print $1}'); fi
    if [ "$digest" != "$standard_v1" ] && [ "$digest" != "$standard_v2" ]; then
        echo "E: Preserved custom $target. Keep your settings in custom/overrides.cfg." >&2
        echo "Move the custom profile outside the config directory before retrying the update." >&2
        exit 1
    fi
fi

ln -sf ${SCRIPT_DIR}/screws_tilt_adjust.py \
    ~/klipper/klippy/extras/screws_tilt_adjust.py

test -d ~/printer_data/config/custom || mkdir -p ~/printer_data/config/custom

ln -sf "$SCRIPT_DIR/$screw_config" "$target"
python3 ${SCRIPT_DIR}/../../scripts/ensure_included.py \
    ~/printer_data/config/custom/main.cfg \
    screws_tilt_adjust.cfg
python3 "${SCRIPT_DIR}/../../scripts/ensure_included.py" \
    ~/printer_data/config/printer.cfg custom/main.cfg

if [ -f ~/printer_data/config/custom/overrides.cfg ]; then
    python3 "$SCRIPT_DIR/../macros/overrides/ensure_m191_settings.py" \
        ~/printer_data/config/custom/overrides.cfg --stc-only
fi

sh ${SCRIPT_DIR}/../../scripts/klippy_code_restart.sh

STATE_DIR=/mnt/UDISK/root/.k2-improvements/installer-state
mkdir -p ${STATE_DIR}
touch ${STATE_DIR}/screws-tilt-firmware-restart-v1
