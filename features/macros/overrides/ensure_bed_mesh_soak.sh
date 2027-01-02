#!/bin/sh
# Plate-aware mesh owns only the mesh soak. Core macros also need machine soak.

set -eu

CFG="${1:-${HOME}/printer_data/config/custom/overrides.cfg}"
include_machine=0
if [ "${2:-}" = --include-machine ]; then
    include_machine=1
fi

[ -f "$CFG" ] || {
    echo "ERROR: overrides config not found: $CFG"
    exit 1
}

if grep -q '^[[:space:]]*variable_bed_mesh_soak:' "$CFG" &&
   { [ "$include_machine" = 0 ] || grep -q '^[[:space:]]*variable_heat_soak:' "$CFG"; }; then
    echo "I: preserving existing variable_bed_mesh_soak in $CFG"
    exit 0
fi

BACKUP="${CFG}.before-bed-mesh-soak-$(date +%s)"
cp -p "$CFG" "$BACKUP"

if ! awk -v include_machine="$include_machine" '
BEGIN { in_vars=0; inserted=0 }
/^\[/ { in_vars=($0 ~ /^\[gcode_macro _START_PRINT_VARS\]$/) }
in_vars && /^[[:space:]]*variable_heat_soak:/ { machine=1 }
in_vars && /^[[:space:]]*variable_bed_mesh_soak:/ { mesh=1 }
in_vars && /^gcode:[[:space:]]*$/ && !inserted {
    if (include_machine && !machine) print "variable_heat_soak: 0                       # Minutes"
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
