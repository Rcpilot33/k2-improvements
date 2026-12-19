#!/bin/ash

set -e

SCRIPT_DIR="$(readlink -f $(dirname $0))"
. "$SCRIPT_DIR/../model.sh"

test -d ~/printer_data/config/custom || mkdir -p ~/printer_data/config/custom

# add the main.cfg to printer.cfg
python3 ${SCRIPT_DIR}/../../../scripts/ensure_included.py \
    ~/printer_data/config/printer.cfg custom/main.cfg
# add the start_print.cfg
ln -sf ${SCRIPT_DIR}/start_print.cfg \
    ~/printer_data/config/custom/start_print.cfg
python3 ${SCRIPT_DIR}/../../../scripts/ensure_included.py \
    ~/printer_data/config/custom/main.cfg start_print.cfg

sh "$SCRIPT_DIR/install_material_registration.sh" "$HOME/printer_data/config/custom" \
    "${KLIPPER_DIR:-/usr/share/klipper}/klippy/extras"

if [ "$macro_model" != F008 ]; then
    echo "I: installing single-Z ($macro_model) startup settings"
    ln -sf "$SCRIPT_DIR/start_print_pro.cfg" ~/printer_data/config/custom/start_print_pro.cfg
    python3 "$SCRIPT_DIR/../../../scripts/ensure_included.py" \
        ~/printer_data/config/custom/main.cfg start_print_pro.cfg
fi

if [ "$macro_model" = F021 ]; then
    purge=k2_standard_purge.cfg
    custom="$macro_config_dir/custom"
    if [ -e "$custom/$purge" ] || [ -L "$custom/$purge" ]; then
        cmp -s "$SCRIPT_DIR/$purge" "$custom/$purge" || {
            echo "E: existing $custom/$purge differs from the managed macro. Review it before updating." >&2
            exit 1
        }
    else
        ln -s "$SCRIPT_DIR/$purge" "$custom/$purge"
    fi
    python3 "$SCRIPT_DIR/../../../scripts/ensure_included.py" "$custom/main.cfg" "$purge"
fi

# Stock PR Touch may stop Creality's artificial-Z approach at the nozzle and
# then enter _HOME_Z at an artificial coordinate near Z=20. Install a
# no-Cartographer-only command wrapper that retreats to Z=30 before _HOME_Z
# performs its first XY move.
ln -sf ${SCRIPT_DIR}/k2_prtouch_safe_xy.py \
    /usr/share/klipper/klippy/extras/k2_prtouch_safe_xy.py
ln -sf ${SCRIPT_DIR}/k2_prtouch_safe_xy.cfg \
    ~/printer_data/config/custom/k2_prtouch_safe_xy.cfg
rm -f /usr/share/klipper/klippy/extras/k2_prtouch_safe_xy.pyc \
    /usr/share/klipper/klippy/extras/__pycache__/k2_prtouch_safe_xy.*.pyc
if [ -f ~/printer_data/config/custom/cartographer.cfg ]; then
    python3 ${SCRIPT_DIR}/../../../scripts/ensure_included.py \
        ~/printer_data/config/custom/main.cfg k2_prtouch_safe_xy.cfg True
else
    python3 ${SCRIPT_DIR}/../../../scripts/ensure_included.py \
        ~/printer_data/config/custom/main.cfg k2_prtouch_safe_xy.cfg
fi

# Creality firmware 1.1.5.5 introduced a cancel-aware command loop, but macro
# templates still bypass it. Enable the narrowly scoped START_PRINT bridge only
# when that firmware API is available.
sh "$SCRIPT_DIR/install_fast_stop.sh" --no-restart
touch /tmp/k2-klippy-code-restart-required

if [ "${1:-}" != "--no-restart" ]; then
    sh "${SCRIPT_DIR}/../../../scripts/klippy_code_restart.sh"
fi
