#!/bin/ash
set -e

CFG="${PRINTER_CFG_DIR:-/mnt/UDISK/printer_data/config}/printer.cfg"
model=$(get_sn_mac.sh model) || exit 1
case "$model" in
    F008|F012) ;;
    *) echo "E: unsupported R3MEN bed model: $model" >&2; exit 1 ;;
esac
BACKUP="${CFG}.r3men-bed.$(date +%Y%m%d-%H%M%S).bak"

echo "#### Installing R3MEN bed thermistor profile ..."

if [ ! -f "$CFG" ]; then
    echo "E: printer.cfg not found at $CFG"
    exit 1
fi

cp "$CFG" "$BACKUP"
echo "I: backup created: $BACKUP"

here=$(dirname "$(readlink -f "$0")")
"${K2_PYTHON:-python3}" -B "$here/configure.py" "$CFG" "$model"

touch /tmp/r3men-bed

echo "I: R3MEN bed thermistor profile installed for $model."
echo "I: when no print is active, run FIRMWARE_RESTART and wait for the complete K2 startup sequence."
echo "I: power-cycle before homing only if that restart reports an error."
