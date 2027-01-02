#!/bin/sh
set -eu
if [ "$(get_sn_mac.sh model 2>/dev/null || true)" = F021 ]; then
    echo 'E: K2 Standard has no factory nozzle camera.' >&2
    exit 1
fi
SCRIPT_DIR=$(cd "$(dirname "$0")" && pwd)
REPO_ROOT=$(cd "$SCRIPT_DIR/../../.." && pwd)
. "$REPO_ROOT/scripts/stock_nozzle_camera.sh"
MODE="${1:-}"
cfg="${PRINTER_CFG_DIR:-/mnt/UDISK/printer_data/config}"
baseline="${MIGRATION_STATE_DIR:-/mnt/UDISK/root/.k2-improvements/installer-state/updater}/verified-setup"
stock_ai_only() {
    grep -Fxq 'setup=stock-probe' "$baseline" &&
    grep -Fxq 'model=K2 Plus' "$baseline" &&
    grep -Fxq 'option=nozzle-usb-cartographer' "$baseline" &&
    [ ! -e "$cfg/custom/cartographer.cfg" ] &&
    grep -Eq '^\[prtouch_v3\][[:space:]]*$' "$cfg/printer.cfg" &&
    ! stock_nozzle_camera_present
}
case "$MODE" in
    --restore-stock-ai)
        stock_ai_only || { echo 'Check the saved PR Touch setup and nozzle camera.' >&2; exit 1; }
        printf 'Factory nozzle camera still removed? Restore AI protection only [y/N]: '
        read -r answer
        case "$answer" in y|Y|yes|YES) MODE=ai-only ;; *) exit 2 ;; esac ;;
    --ai-only) MODE=ai-only ;;
    --power) MODE=power ;;
    --refresh) MODE=refresh ;;
    --remove) MODE=remove ;;
    ''|--ota-repair)
        echo 'JimmyV nozzle-camera replacement:'
        echo '  1. Disable nozzle-camera AI only (Cartographer uses other USB)'
        echo '  2. Disable nozzle-camera AI AND protect nozzle USB rail power'
        last_choice=2
        if [ "$MODE" != --ota-repair ]; then
            echo '  3. Remove protection (refit factory camera / rewire probe first)'
            last_choice=3
        fi
        echo '  0. Back'
        printf 'Select [0-%s]: ' "$last_choice"
        read -r choice
        case "$choice" in
            1) MODE=ai-only ;;
            2)
                printf 'Cartographer is wired to the nozzle-camera USB connector? [y/N]: '
                read -r answer
                case "$answer" in y|Y|yes|YES) MODE=power ;; *) exit 2 ;; esac
                ;;
            3) [ "$MODE" != --ota-repair ] || exit 2; MODE=remove ;;
            *) exit 2 ;;
        esac
        ;;
    *) echo 'ERROR: invalid nozzle-camera protection option' >&2; exit 1 ;;
esac
if [ "${1:-}" = --restore-stock-ai ]; then
    : # Confirmed above. Never restore the Cartographer startup dependency.
elif [ "$MODE" = refresh ] && grep -Fxq '# usb_power_hold: 0' "$cfg/custom/k2_nozzle_camera_guard.cfg" &&
     stock_ai_only; then
    MODE=ai-only
elif [ "$MODE" != remove ]; then
    stock_nozzle_camera_is_jimmyv || {
        echo 'ERROR: select a JimmyV mount first' >&2; exit 1;
    }
fi
stock_nozzle_camera_require_idle || {
    echo 'ERROR: printer must be confirmed idle before changing camera protection' >&2; exit 1;
}
if [ "$MODE" != remove ] && stock_nozzle_camera_present; then
    sh "$REPO_ROOT/installer/extras/nozzle-camera/uninstall.sh" --no-restart
fi
"${K2_PYTHON:-python3}" "$SCRIPT_DIR/configure.py" "$MODE"
if [ "$MODE" != remove ] && grep -q '^# usb_power_hold: 1$' \
    "${PRINTER_CFG_DIR:-/mnt/UDISK/printer_data/config}/custom/k2_nozzle_camera_guard.cfg"; then
    # Refreshing the failed v1 boot hook must also restore power before restart.
    "${K2_SYSTEM_ROOT:-}/etc/init.d/k2-nozzle-usb" start
fi
echo 'I: nozzle-camera protection configured; enclosure-camera AI settings preserved'
echo 'I: USB power was not switched off; use manual flow and pressure-advance calibration'
if [ "$MODE" != remove ]; then
    echo 'I: power-cycle while idle after initial setup so the factory application reloads camera preferences'
fi
sh "$REPO_ROOT/scripts/klippy_code_restart.sh"
