#!/bin/sh
# Add the bed-mesh-only soak default to a preserved overrides.cfg when missing.

set -eu

CFG="${1:-${HOME}/printer_data/config/custom/overrides.cfg}"

[ -f "$CFG" ] || {
    echo "ERROR: overrides config not found: $CFG"
    exit 1
}

if grep -q '^[[:space:]]*variable_bed_mesh_soak:' "$CFG" &&
   grep -q '^[[:space:]]*variable_heat_soak:' "$CFG"; then
    echo "I: preserving existing variable_bed_mesh_soak in $CFG"
    exit 0
fi

BACKUP="${CFG}.before-bed-mesh-soak-$(date +%s)"
cp -p "$CFG" "$BACKUP"

if ! awk '
BEGIN { in_vars=0; inserted=0 }
/^\[/ { in_vars=($0 ~ /^\[gcode_macro _START_PRINT_VARS\]$/) }
in_vars && /^[[:space:]]*variable_heat_soak:/ { machine=1 }
in_vars && /^[[:space:]]*variable_bed_mesh_soak:/ { mesh=1 }
in_vars && /^gcode:[[:space:]]*$/ && !inserted {
    if (!machine) print "variable_heat_soak: 0                       # Minutes"
    if (!mesh) print "variable_bed_mesh_soak: 5                   # Minutes; use 0 when the printer is already heat soaked"
    inserted=1
}
{ print }
END { if (!inserted) exit 1 }
' "$CFG" > "${CFG}.new"; then
    rm -f "${CFG}.new"
    echo "ERROR: could not add variable_bed_mesh_soak to $CFG"
    echo "       backup retained at $BACKUP"
    exit 1
fi

mv "${CFG}.new" "$CFG"
echo "I: added missing soak defaults to $CFG"
echo "I: overrides backup at $BACKUP"
