#!/bin/sh
# Switch Cartographer mount offsets without modifying cartographer.cfg.
#
# cartographer.cfg remains the Stranula/default baseline. JimmyV profile values are
# written to custom/overrides.cfg, which is included later and therefore wins.

set -eu

SCRIPT_DIR=$(cd "$(dirname "$0")" && pwd)
. "$SCRIPT_DIR/../../../features/cartographer/mesh_limits.sh"
RESTART_SCRIPT="$SCRIPT_DIR/../../../scripts/firmware_restart.sh"
. "$SCRIPT_DIR/../../../scripts/stock_nozzle_camera.sh"
CFG_ROOT="${PRINTER_CFG_DIR:-/mnt/UDISK/printer_data/config}"
PRINTER_CFG="$CFG_ROOT/printer.cfg"
CARTO_CFG="$CFG_ROOT/custom/cartographer.cfg"
OVERRIDES_CFG="$CFG_ROOT/custom/overrides.cfg"

[ -f "$PRINTER_CFG" ] || { echo "ERROR: $PRINTER_CFG not found"; exit 1; }
[ -f "$CARTO_CFG" ] || { echo "ERROR: $CARTO_CFG not found - install Cartographer first"; exit 1; }
[ -f "$OVERRIDES_CFG" ] || { echo "ERROR: $OVERRIDES_CFG not found - install overrides first"; exit 1; }

cfg_value() {
    awk -v wanted_section="$2" -v wanted_key="$3" '
        /^\[/ { section = $0 }
        section == "[" wanted_section "]" && $0 ~ "^[ \t]*" wanted_key "[ \t]*:" {
            line = $0
            sub(/^[^:]*:[ \t]*/, "", line)
            sub(/[ \t]*#.*$/, "", line)
            sub(/[ \t]*$/, "", line)
            print line
            exit
        }
    ' "$1"
}

STOCK_ENDSTOP=$(cfg_value "$PRINTER_CFG" stepper_y position_endstop)
STOCK_MIN=$(cfg_value "$PRINTER_CFG" stepper_y position_min)
CARTO_X=$(cfg_value "$CARTO_CFG" cartographer x_offset)
CARTO_Y=$(cfg_value "$CARTO_CFG" cartographer y_offset)
CARTO_MESH_MIN=$(cfg_value "$CARTO_CFG" bed_mesh mesh_min)
CARTO_MESH_MAX=$(cfg_value "$CARTO_CFG" bed_mesh mesh_max)
CARTO_ENDSTOP=$(cfg_value "$CARTO_CFG" stepper_y position_endstop)
CARTO_MIN=$(cfg_value "$CARTO_CFG" stepper_y position_min)

[ -n "$STOCK_ENDSTOP" ] || {
    echo "ERROR: [stepper_y] position_endstop not found in $PRINTER_CFG"
    exit 1
}
[ -n "$STOCK_MIN" ] || {
    echo "ERROR: [stepper_y] position_min not found in $PRINTER_CFG"
    exit 1
}

CURRENT_Y=$(cfg_value "$OVERRIDES_CFG" cartographer y_offset)
CURRENT_MESH_MIN=$(cfg_value "$OVERRIDES_CFG" bed_mesh mesh_min)
CURRENT_MESH_MAX=$(cfg_value "$OVERRIDES_CFG" bed_mesh mesh_max)
CURRENT_FRONT_TRAVEL=$(cfg_value "$OVERRIDES_CFG" k2_cartographer_scan_guard mesh_front_travel)
CURRENT_MOUNT=$(cfg_value "$OVERRIDES_CFG" k2_cartographer_scan_guard mount_profile)

if [ "$CURRENT_Y" = "36" ] && { [ "$CURRENT_MESH_MIN" = "5, 36" ] || [ "$CURRENT_MESH_MIN" = "5, 30" ]; } && [ "$CURRENT_MESH_MAX" = "$JIMMYV_MESH_MAX" ]; then
    CURRENT_PROFILE="JimmyV legacy back-mount"
elif [ "$CURRENT_Y" = "12" ] && { [ "$CURRENT_MESH_MIN" = "5, 12" ] || [ "$CURRENT_MESH_MIN" = "5, 6" ]; } && [ "$CURRENT_MESH_MAX" = "$JIMMYV_MESH_MAX" ]; then
    CURRENT_PROFILE="JimmyV final back-mount without 3DO camera"
elif [ "$CURRENT_Y" = "17" ] && { [ "$CURRENT_MESH_MIN" = "5, 17" ] || [ "$CURRENT_MESH_MIN" = "5, 11" ]; } && [ "$CURRENT_MESH_MAX" = "$JIMMYV_MESH_MAX" ]; then
    CURRENT_PROFILE="JimmyV final back-mount with 3DO camera"
elif [ -z "$CURRENT_Y" ] && [ -z "$CURRENT_MESH_MIN" ] && [ -z "$CURRENT_MESH_MAX" ]; then
    CURRENT_PROFILE="Stranula/default (cartographer.cfg baseline)"
else
    CURRENT_PROFILE="custom/mixed overrides"
fi

echo
echo "=== Cartographer mount setup ==="
echo
echo "Current profile: $CURRENT_PROFILE"
echo
echo "Stranula/default baseline from cartographer.cfg:"
echo "  x_offset:         ${CARTO_X:-not set}"
echo "  y_offset:         ${CARTO_Y:-not set}"
echo "  mesh_min:         ${CARTO_MESH_MIN:-not set}"
echo "  mesh_max:         ${CARTO_MESH_MAX:-not set}"
echo "  position_endstop: ${CARTO_ENDSTOP:-not set}"
echo "  position_min:     ${CARTO_MIN:-not set}"
echo
echo "Stock printer.cfg stepper_y values:"
echo "  position_endstop: $STOCK_ENDSTOP"
echo "  position_min:     $STOCK_MIN"
echo
if [ "$CARTO_MODEL" = F021 ]; then
    echo 'K2 Standard profile. Verify the physical mount and clearance before homing.'
    echo 'Stranula assumes 5.8 mm spacers and nozzle Y >= 2.8. JimmyV uses stock Y travel.'
fi
echo "Pick your mount:"
echo "  1. Stranula/default - remove mount overrides and use cartographer.cfg"
echo "  2. JimmyV legacy UNTESTED       - y=36, mesh=5,36 to $JIMMYV_MESH_MAX"
echo "  3. JimmyV final no 3DO          - y=12, mesh=5,12 to $JIMMYV_MESH_MAX"
echo "  4. JimmyV final 3DO             - y=17, mesh=5,17 to $JIMMYV_MESH_MAX"
echo "  5. Custom - enter offsets, mesh limits, and stepper_y source"
echo "  b. Cancel"
echo
printf 'Choose: '
read -r choice

case "$choice" in
    1) PROFILE=stranula; LABEL='Stranula/default' ;;
    2) PROFILE=jimmyv_legacy; LABEL='JimmyV legacy back-mount' ;;
    3) PROFILE=jimmyv_final_12; LABEL='JimmyV final back-mount without 3DO camera' ;;
    4) PROFILE=jimmyv_final_17; LABEL='JimmyV final back-mount with 3DO camera' ;;
    5)
        PROFILE=custom
        LABEL='custom mount'

        CURRENT_X=$(cfg_value "$OVERRIDES_CFG" cartographer x_offset)

        DEFAULT_X="${CURRENT_X:-$CARTO_X}"
        DEFAULT_Y="${CURRENT_Y:-$CARTO_Y}"
        DEFAULT_MESH_MIN="${CURRENT_MESH_MIN:-$CARTO_MESH_MIN}"
        DEFAULT_MESH_MAX="${CURRENT_MESH_MAX:-$CARTO_MESH_MAX}"

        printf '  x_offset (default %s): ' "$DEFAULT_X"
        read -r CUSTOM_X
        CUSTOM_X="${CUSTOM_X:-$DEFAULT_X}"
        printf '  y_offset (default %s): ' "$DEFAULT_Y"
        read -r CUSTOM_Y
        CUSTOM_Y="${CUSTOM_Y:-$DEFAULT_Y}"
        printf '  mesh_min as X, Y (default %s): ' "$DEFAULT_MESH_MIN"
        read -r CUSTOM_MESH_MIN
        CUSTOM_MESH_MIN="${CUSTOM_MESH_MIN:-$DEFAULT_MESH_MIN}"
        printf '  mesh_max as X, Y (default %s): ' "$DEFAULT_MESH_MAX"
        read -r CUSTOM_MESH_MAX
        CUSTOM_MESH_MAX="${CUSTOM_MESH_MAX:-$DEFAULT_MESH_MAX}"

        for value in "$CUSTOM_X" "$CUSTOM_Y"; do
            awk -v value="$value" 'BEGIN {
                if (value !~ /^[-+]?[0-9]+([.][0-9]+)?$/ || value < -100 || value > 100) exit 1
            }' || { echo "ERROR: invalid offset '$value' (expected -100..100)"; exit 1; }
        done
        for value in "$CUSTOM_MESH_MIN" "$CUSTOM_MESH_MAX"; do
            awk -v value="$value" 'BEGIN {
                count = split(value, pair, ",")
                for (i = 1; i <= count; i++) gsub(/^[ \t]+|[ \t]+$/, "", pair[i])
                number = "^[-+]?[0-9]+([.][0-9]+)?$"
                if (count != 2 || pair[1] !~ number || pair[2] !~ number) exit 1
            }' || { echo "ERROR: invalid mesh coordinate '$value' (expected X, Y)"; exit 1; }
        done

        echo "  stepper_y source:"
        echo "    1. Cartographer baseline ($CARTO_ENDSTOP / $CARTO_MIN from cartographer.cfg)"
        echo "    2. Stock printer.cfg ($STOCK_ENDSTOP / $STOCK_MIN)"
        printf '  Choose (default 1): '
        read -r CUSTOM_STEPPER
        CUSTOM_STEPPER="${CUSTOM_STEPPER:-1}"
        case "$CUSTOM_STEPPER" in
            1) CUSTOM_STEPPER=baseline ;;
            2) CUSTOM_STEPPER=stock ;;
            *) echo "ERROR: stepper_y choice must be 1 or 2"; exit 1 ;;
        esac
        ;;
    *) echo "cancelled"; exit 0 ;;
esac

if [ "$CARTO_MODEL" = F021 ] && [ "$PROFILE" = custom ]; then
    y_min="$CARTO_MIN"
    if [ "$CUSTOM_STEPPER" = stock ]; then y_min="$STOCK_MIN"; fi
    awk -v lo="$CUSTOM_MESH_MIN" -v hi="$CUSTOM_MESH_MAX" \
        -v dx="$CUSTOM_X" -v dy="$CUSTOM_Y" -v ymin="$y_min" 'BEGIN {
        split(lo, a, ","); split(hi, b, ",")
        for (i = 1; i <= 2; i++)
            if (a[i]+0 < 0 || b[i]+0 > 260 || a[i]+0 >= 130 || b[i]+0 <= 130) exit 1
        if (a[1]-dx < -12 || b[1]-dx > 262 || a[2]-dy < ymin+0 || b[2]-dy > 296.5) exit 1
    }' || { echo 'ERROR: K2 Standard mesh must cover 130,130 within bed and nozzle travel' >&2; exit 1; }
fi

FRONT_TRAVEL=0
KEEP_MESH_MAX=0
# F021 homes at -3 mm. Never extend past factory travel.
case "$CARTO_MODEL:$PROFILE" in
    F021:*) ;;
    *:jimmyv_*)
        FRONT_DEFAULT=n
        if [ "$CURRENT_MOUNT" = "$PROFILE" ] && [ "$CURRENT_FRONT_TRAVEL" = 6 ]; then
            FRONT_DEFAULT=y
        fi
        echo
        echo 'Optional mesh-only front travel to nozzle Y=-6 mm (hardware testing required).'
        echo 'JimmyV mounts use no Y-homing spacers. Verify the installed mount clears Y=-6 before enabling.'
        echo 'Homing zero and normal jog/print limits are not changed by this option.'
        printf 'Clearance confirmed; enable the 6 mm mesh extension? [y/n, default %s]: ' "$FRONT_DEFAULT"
        IFS= read -r FRONT_ANSWER || FRONT_ANSWER=
        case "${FRONT_ANSWER:-$FRONT_DEFAULT}" in
            y|Y|yes|YES)
                # Upgrade the runtime guard before writing config that uses it.
                GUARD="${KLIPPER_DIR:-/usr/share/klipper}/klippy/extras/k2_cartographer_scan_guard.py"
                grep -q 'FRONT_LIMIT = -6.0' "$GUARD" 2>/dev/null || {
                    echo 'ERROR: apply the Cartographer mesh-front migration first; no settings changed' >&2
                    exit 1
                }
                awk -v value="$STOCK_MIN" 'BEGIN {
                    exit !(value ~ /^[-+]?[0-9]+([.][0-9]+)?$/ && value + 0 <= -6)
                }' || {
                    echo 'ERROR: stock Y travel does not permit -6 mm; no settings changed' >&2
                    exit 1
                }
                FRONT_TRAVEL=6
                ;;
            n|N|no|NO) ;;
            *) echo 'ERROR: answer y or n; no settings changed' >&2; exit 1 ;;
        esac

        # A mount change sets the front edge. Keep tighter user limits on
        # the right and rear unless the operator explicitly resets them.
        if [ -n "$CURRENT_MESH_MAX" ] && [ "$CURRENT_MESH_MAX" != "$JIMMYV_MESH_MAX" ]; then
            echo "Current mesh_max: $CURRENT_MESH_MAX. JimmyV preset: $JIMMYV_MESH_MAX."
            if awk -v current="$CURRENT_MESH_MAX" -v preset="$JIMMYV_MESH_MAX" -v center="$MESH_ZERO_REFERENCE" '
                BEGIN {
                    if (split(current, v, ",") != 2) exit 1
                    split(preset, limit, ",")
                    split(center, ref, ",")
                    for (i = 1; i <= 2; i++) {
                        if (v[i] !~ /^[ \t]*[0-9]+([.][0-9]+)?[ \t]*$/ ||
                            v[i]+0 <= ref[i]+0 || v[i]+0 > limit[i]+0) exit 1
                    }
                }'; then
                KEEP_MESH_MAX=1
            else
                echo "Current mesh_max cannot be carried over. Press Enter to cancel."
            fi
            printf 'Replace the current mesh_max with the preset? [y/N]: '
            IFS= read -r RESET_MAX || exit 1
            case "$RESET_MAX" in
                y|Y|yes|YES) KEEP_MESH_MAX=0 ;;
                ''|n|N|no|NO)
                    if [ "$KEEP_MESH_MAX" = 0 ]; then echo "cancelled"; exit 0; fi
                    echo "Keeping mesh_max: $CURRENT_MESH_MAX" ;;
                *) echo 'ERROR: answer y or n; no settings changed' >&2; exit 1 ;;
            esac
        fi
        ;;
esac

CUSTOM_X="${CUSTOM_X:-}"
CUSTOM_Y="${CUSTOM_Y:-}"
CUSTOM_MESH_MIN="${CUSTOM_MESH_MIN:-}"
CUSTOM_MESH_MAX="${CUSTOM_MESH_MAX:-}"
CUSTOM_STEPPER="${CUSTOM_STEPPER:-baseline}"

NEW_CFG="${OVERRIDES_CFG}.new"
trap 'rm -f "$NEW_CFG"' EXIT HUP INT TERM

awk -v profile="$PROFILE" -v front_travel="$FRONT_TRAVEL" -v stock_endstop="$STOCK_ENDSTOP" -v stock_min="$STOCK_MIN" \
    -v jimmyv_mesh_max="$JIMMYV_MESH_MAX" -v keep_mesh_max="$KEEP_MESH_MAX" \
    -v custom_x="$CUSTOM_X" -v custom_y="$CUSTOM_Y" \
    -v custom_mesh_min="$CUSTOM_MESH_MIN" -v custom_mesh_max="$CUSTOM_MESH_MAX" \
    -v custom_stepper="$CUSTOM_STEPPER" '
function emit_values(section) {
    if (profile == "stranula") return
    if (profile == "jimmyv_legacy" && section == "[cartographer]") {
        print "# cartographer-offset-setup: JimmyV legacy mount"
        print "y_offset: 36"
    } else if (profile == "jimmyv_legacy" && section == "[bed_mesh]") {
        print "# cartographer-offset-setup: JimmyV legacy mount"
        print "mesh_min: 5, " 36 - front_travel
        if (!keep_mesh_max) print "mesh_max: " jimmyv_mesh_max
    } else if (profile == "jimmyv_final_12" && section == "[cartographer]") {
        print "# cartographer-offset-setup: JimmyV final mount without 3DO camera"
        print "y_offset: 12"
    } else if (profile == "jimmyv_final_12" && section == "[bed_mesh]") {
        print "# cartographer-offset-setup: JimmyV final mount without 3DO camera"
        print "mesh_min: 5, " 12 - front_travel
        if (!keep_mesh_max) print "mesh_max: " jimmyv_mesh_max
    } else if (profile == "jimmyv_final_17" && section == "[cartographer]") {
        print "# cartographer-offset-setup: JimmyV final mount with 3DO camera"
        print "y_offset: 17"
    } else if (profile == "jimmyv_final_17" && section == "[bed_mesh]") {
        print "# cartographer-offset-setup: JimmyV final mount with 3DO camera"
        print "mesh_min: 5, " 17 - front_travel
        if (!keep_mesh_max) print "mesh_max: " jimmyv_mesh_max
    } else if (profile ~ /^jimmyv_/ && front_travel > 0 && section == "[k2_cartographer_scan_guard]") {
        print "# cartographer-offset-setup: mesh-only front travel"
        print "mount_profile: " profile
        print "mesh_front_travel: " front_travel
    } else if ((profile == "jimmyv_legacy" || profile == "jimmyv_final_12" || profile == "jimmyv_final_17") && section == "[stepper_y]") {
        print "# cartographer-offset-setup: restore stock printer.cfg values"
        print "position_endstop: " stock_endstop
        print "position_min: " stock_min
    } else if (profile == "custom" && section == "[cartographer]") {
        print "# cartographer-offset-setup: custom mount"
        print "x_offset: " custom_x
        print "y_offset: " custom_y
    } else if (profile == "custom" && section == "[bed_mesh]") {
        print "# cartographer-offset-setup: custom mount"
        print "mesh_min: " custom_mesh_min
        print "mesh_max: " custom_mesh_max
    } else if (profile == "custom" && custom_stepper == "stock" && section == "[stepper_y]") {
        print "# cartographer-offset-setup: restore stock printer.cfg values"
        print "position_endstop: " stock_endstop
        print "position_min: " stock_min
    }
}
function is_managed_key(section, line) {
    if (keep_mesh_max && section == "[bed_mesh]" && line ~ /^[ \t]*mesh_max[ \t]*:/) return 0
    if (section == "[cartographer]" && line ~ /^[ \t]*[xy]_offset[ \t]*:/) return 1
    if (section == "[bed_mesh]" && line ~ /^[ \t]*mesh_(min|max)[ \t]*:/) return 1
    if (section == "[stepper_y]" && line ~ /^[ \t]*position_(endstop|min)[ \t]*:/) return 1
    if (section == "[k2_cartographer_scan_guard]" && line ~ /^[ \t]*(mount_profile|mesh_front_travel)[ \t]*:/) return 1
    return 0
}
/^\[/ {
    section = $0
    seen[section] = 1
    print
    emit_values(section)
    next
}
/^[ \t]*#[ \t]*cartographer-offset-setup:/ { next }
is_managed_key(section, $0) { next }
{ print }
END {
    if (profile != "stranula") {
        if (!("[cartographer]" in seen)) {
            print ""
            print "[cartographer]"
            emit_values("[cartographer]")
        }
        if (!("[bed_mesh]" in seen)) {
            print ""
            print "[bed_mesh]"
            emit_values("[bed_mesh]")
        }
        if (profile ~ /^jimmyv_/ && front_travel > 0 && !("[k2_cartographer_scan_guard]" in seen)) {
            print ""
            print "[k2_cartographer_scan_guard]"
            emit_values("[k2_cartographer_scan_guard]")
        }
        if (!("[stepper_y]" in seen) && (profile == "jimmyv_legacy" || profile == "jimmyv_final_12" || profile == "jimmyv_final_17" || custom_stepper == "stock")) {
            print ""
            print "[stepper_y]"
            emit_values("[stepper_y]")
        }
    }
}
' "$OVERRIDES_CFG" > "$NEW_CFG"

# If a JimmyV profile caused these sections to be created, do not leave empty section
# headers behind when switching back to the baseline profile.
if [ "$PROFILE" = "stranula" ] || { [ "$PROFILE" = "custom" ] && [ "$CUSTOM_STEPPER" = "baseline" ]; }; then
    CLEAN_CFG="${NEW_CFG}.clean"
    awk '
    function flush_section() {
        if (!drop_if_empty || has_content) printf "%s", buffered
        buffered = ""
        drop_if_empty = 0
        has_content = 0
    }
    /^\[/ {
        flush_section()
        drop_if_empty = ($0 == "[cartographer]" || $0 == "[stepper_y]" || $0 == "[k2_cartographer_scan_guard]")
        buffered = $0 ORS
        next
    }
    {
        buffered = buffered $0 ORS
        if ($0 !~ /^[ \t]*$/) has_content = 1
    }
    END { flush_section() }
    ' "$NEW_CFG" > "$CLEAN_CFG"
    mv "$CLEAN_CFG" "$NEW_CFG"
fi

REMOVE_STOCK_CAMERA=0
case "$PROFILE" in
    jimmyv_*)
        if [ "$CARTO_MODEL" != F021 ] && stock_nozzle_camera_present; then
            REMOVE_STOCK_CAMERA=1
            echo "I: JimmyV mounts replace the factory nozzle camera; its installed stream will be removed"
        fi
        ;;
esac
if cmp -s "$OVERRIDES_CFG" "$NEW_CFG" && [ "$REMOVE_STOCK_CAMERA" -eq 0 ]; then
    echo "I: $LABEL is already configured - no change"
    exit 0
fi

# A mount change alters homing coordinates as well as mesh limits. Standalone
# use must not interrupt a print, and an unavailable API is not proof of idle.
# Full setup already requires an idle printer and defers its one final restart.
[ -f "$RESTART_SCRIPT" ] || { echo "ERROR: protected restart helper not found"; exit 1; }
if [ "${K2_DEFER_FIRMWARE_RESTART:-0}" != "1" ]; then
    if [ -n "${K2_CURL:-}" ]; then
        CURL=$K2_CURL
    elif [ -x /opt/bin/curl ]; then
        CURL=/opt/bin/curl
    elif command -v curl >/dev/null 2>&1; then
        CURL=$(command -v curl)
    else
        echo "ERROR: cannot confirm printer is idle; curl is required"
        exit 1
    fi
    if ! ACTIVITY=$("$CURL" -fsS --max-time 3 \
        "${MOONRAKER_URL:-http://127.0.0.1:7125}/printer/objects/query?print_stats=state" \
        2>/dev/null); then
        echo "ERROR: could not confirm printer is idle; mount settings were not changed"
        exit 1
    fi
    if printf '%s' "$ACTIVITY" | grep -qE '"state"[[:space:]]*:[[:space:]]*"(printing|paused)"'; then
        echo "ERROR: cannot change mount settings while printing or paused"
        exit 1
    fi
    if ! printf '%s' "$ACTIVITY" | grep -q '"print_stats"' || \
       ! printf '%s' "$ACTIVITY" | grep -qE '"state"[[:space:]]*:[[:space:]]*"(standby|complete|cancelled|error)"'; then
        echo "ERROR: could not confirm printer is idle; mount settings were not changed"
        exit 1
    fi
fi

if [ "$REMOVE_STOCK_CAMERA" -eq 1 ]; then
    sh "$SCRIPT_DIR/../nozzle-camera/uninstall.sh" --no-restart || {
        echo "ERROR: stock-camera removal failed; mount settings were not changed" >&2
        exit 1
    }
fi

BACKUP="${OVERRIDES_CFG}.before-cartographer-offset-$(date +%s)"
cp "$OVERRIDES_CFG" "$BACKUP"
mv "$NEW_CFG" "$OVERRIDES_CFG"
trap - EXIT HUP INT TERM

# Keep recovery useful without filling custom/ after repeated mount testing.
# The glob is deliberately limited to backups created by this installer.
OLD_BACKUPS=$(ls -1t "${OVERRIDES_CFG}.before-cartographer-offset-"* 2>/dev/null | awk 'NR > 2')
if [ -n "$OLD_BACKUPS" ]; then
    printf '%s\n' "$OLD_BACKUPS" | while IFS= read -r old_backup; do
        if rm -f "$old_backup"; then
            echo "I: removed old backup $old_backup"
        else
            echo "W: could not remove old backup $old_backup"
        fi
    done
fi

echo
echo "I: applied $LABEL"
echo "I: cartographer.cfg was not changed"
echo "I: backup at $BACKUP"
if ! sh "$RESTART_SCRIPT"; then
    echo "ERROR: mount settings were saved, but the protected restart failed" >&2
    echo "ERROR: check Fluidd and power-cycle before homing" >&2
    exit 1
fi
if [ "${K2_DEFER_FIRMWARE_RESTART:-0}" != "1" ]; then
    echo "I: mount settings are active; protected restart completed"
fi
