#!/bin/sh
# Per-feature install detection. Each function returns 0 if installed, 1 if not.

_load_stock_nozzle_camera_helpers() {
    command -v stock_nozzle_camera_available >/dev/null 2>&1 ||
        . "${INSTALLER_DIR:-${SCRIPT_DIR:-/mnt/UDISK/root/k2-improvements}}/scripts/stock_nozzle_camera.sh"
}
is_stock_nozzle_camera_available() {
    [ "${K2_PRINTER_MODEL:-}" != F021 ] || return 1
    _load_stock_nozzle_camera_helpers && stock_nozzle_camera_available
}
is_nozzle_camera_mount_compatible() {
    _load_stock_nozzle_camera_helpers && stock_nozzle_camera_mount_compatible
}
is_nozzle_usb_cartographer() {
    [ "${K2_PRINTER_MODEL:-}" != F021 ] || return 1
    local custom="${PRINTER_CFG_DIR:-/mnt/UDISK/printer_data/config}/custom"
    local klipper="${KLIPPER_DIR:-/usr/share/klipper}"
    [ -e "$custom/k2_nozzle_camera_guard.cfg" ] &&
    [ -e "$klipper/klippy/extras/k2_nozzle_camera_guard.py" ] &&
    grep -q '^\[include k2_nozzle_camera_guard\.cfg\]$' "$custom/main.cfg" 2>/dev/null
    [ "$?" -eq 0 ] || return 1
    if grep -q '^# usb_power_hold: 1$' "$custom/k2_nozzle_camera_guard.cfg"; then
        grep -q 'k2-improvements: Cartographer nozzle USB power guard' \
            "${K2_SYSTEM_ROOT:-}/usr/bin/nozzle_cam_power.sh" 2>/dev/null &&
        [ -e "${K2_SYSTEM_ROOT:-}/etc/rc.d/S53k2-nozzle-usb" ] &&
        grep -q '^DEPEND=board_init$' "${K2_SYSTEM_ROOT:-}/etc/init.d/k2-nozzle-usb" &&
        grep -q '^DEPEND=.*[,=]k2-nozzle-usb\([,]\|$\)' "${K2_SYSTEM_ROOT:-}/etc/init.d/klipper" &&
        grep -q '^    /etc/init.d/k2-nozzle-usb start || return 1$' "${K2_SYSTEM_ROOT:-}/etc/init.d/klipper"
    fi
}

is_entware()       { [ -x /opt/bin/opkg ]; }
is_better_root()   { grep -q '^root:.*:/mnt/UDISK/root:' /etc/passwd 2>/dev/null; }
has_cartographer_configuration() {
    [ -f "$PRINTER_CFG_DIR/custom/cartographer.cfg" ] ||
    grep -q '^\[cartographer\]' "$PRINTER_CFG_DIR/printer.cfg" 2>/dev/null
}
is_cartographer() {
    local klipper_dir="${KLIPPER_DIR:-/usr/share/klipper}"
    has_cartographer_configuration &&
    [ -e "$klipper_dir/klippy/extras/cartographer.py" ] &&
    grep -q '^class TriggerDispatch' "$klipper_dir/klippy/mcu.py" 2>/dev/null
}
is_cartographer_setup_complete() {
    [ ! -e "$PRINTER_CFG_DIR/custom/.cartographer-install-pending" ] && cartographer_core_ready || return 1
    local cfg="$PRINTER_CFG_DIR/custom/cartographer.cfg"
    case "${K2_PRINTER_MODEL:-}" in
        F021)
            grep -Fxq 'zero_reference_position: 130, 130' "$cfg" &&
            grep -Fxq 'mesh_max: 250, 240' "$cfg" &&
            grep -Fxq '[gcode_macro _HOME_Z]' "$cfg" ;;
        F012) grep -Fxq '[gcode_macro _HOME_Z]' "$cfg" ;;
    esac
}
is_moonraker()     { [ -d /mnt/UDISK/printer_data/moonraker ] || [ -f /mnt/UDISK/printer_data/config/moonraker.conf ]; }
cartographer_core_ready() {
    is_cartographer &&
    [ -s "$PRINTER_CFG_DIR/printer.cfg" ] &&
    ! grep -q '^[[:space:]]*\[prtouch_v3\][[:space:]]*$' "$PRINTER_CFG_DIR/printer.cfg"
}
is_managed_moonraker() { [ -d "${HOME:-/mnt/UDISK/root}/moonraker/.git" ]; }
is_cartographer_preparation() {
    local custom="$PRINTER_CFG_DIR/custom"
    [ -s "${KLIPPER_DIR:-/usr/share/klipper}/klippy/extras/k2_prtouch_version_compat.py" ] &&
    grep -Fxq '[k2_prtouch_version_compat]' "$custom/k2_prtouch_version_compat.cfg" 2>/dev/null &&
    grep -Fxq '[include k2_prtouch_version_compat.cfg]' "$custom/main.cfg" 2>/dev/null
}
is_cartographer_registered() {
    local custom="$PRINTER_CFG_DIR/custom"
    [ ! -e "$custom/.cartographer-registration-pending" ] &&
    is_cartographer_preparation &&
    [ -f "${KLIPPER_DIR:-/usr/share/klipper}/klippy/extras/k2_cartographer_touchscreen.py" ] &&
    [ -f "$custom/k2_cartographer_touchscreen.cfg" ] &&
    grep -Fxq '[include k2_cartographer_touchscreen.cfg]' "$custom/main.cfg" &&
    is_carto_macros &&
    grep -Fxq '[include custom/main.cfg]' "$PRINTER_CFG_DIR/printer.cfg" || return 1
    if ! grep -q '^\[cartographer\]' "$PRINTER_CFG_DIR/printer.cfg"; then
        [ -f "$custom/cartographer.cfg" ] &&
        grep -Fxq '[include cartographer.cfg]' "$custom/main.cfg" || return 1
    fi
    grep -Fxq '[update_manager cartographer]' "$PRINTER_CFG_DIR/updates/cartographer.cfg" &&
    grep -Fxq '[include updates/cartographer.cfg]' "$PRINTER_CFG_DIR/moonraker.conf" &&
    grep -Fxq cartographer "${PRINTER_CFG_DIR%/*}/moonraker.asvc"
}
is_fluidd()        { grep -ilq 'crealityk2' /usr/share/fluidd/assets/*.js 2>/dev/null; }
is_macros() {
    local custom="$PRINTER_CFG_DIR/custom"
    local main="$custom/main.cfg"
    [ -f "$main" ] && [ -f "$custom/m191.cfg" ] || return 1
    if [ -f "$custom/cartographer.cfg" ] &&
       grep -q '^\[include k2_prtouch_safe_xy\.cfg\]$' "$main" 2>/dev/null; then
        return 1
    fi
    if [ "${K2_PRINTER_MODEL:-}" = F021 ]; then
        grep -Fxq '[gcode_macro _K2_STANDARD]' "$custom/m191.cfg" &&
        grep -Fxq '[include k2_standard_purge.cfg]' "$main" &&
        cmp -s "$custom/k2_standard_purge.cfg" "$INSTALLER_DIR/features/macros/start_print/k2_standard_purge.cfg" &&
        ! grep -Eq '^\[include (m191_settings|k2_m141_guard)\.cfg\]$' "$main" || return 1
    fi
    if [ "${K2_PRINTER_MODEL:-}" = F012 ] || [ "${K2_PRINTER_MODEL:-}" = F021 ]; then
        [ -e "$custom/start_print_pro.cfg" ] &&
            grep -q '^\[include start_print_pro\.cfg\]$' "$main" 2>/dev/null || return 1
    fi
    [ -e "$custom/start_print.cfg" ] &&
    [ -e "$custom/bed_mesh.cfg" ] &&
    [ -f "$custom/overrides.cfg" ] &&
    grep -Fxq '[include custom/main.cfg]' "$PRINTER_CFG_DIR/printer.cfg" 2>/dev/null &&
    grep -q '^\[include start_print\.cfg\]$' "$main" 2>/dev/null &&
    grep -q '^\[include m191\.cfg\]$' "$main" 2>/dev/null &&
    grep -q '^\[include bed_mesh\.cfg\]$' "$main" 2>/dev/null &&
    grep -q '^\[include overrides\.cfg\]$' "$main" 2>/dev/null
}
is_start_print_fast_stop_eligible() {
    command -v detect_printer_fw >/dev/null 2>&1 &&
    command -v printer_fw_at_least >/dev/null 2>&1 &&
    is_macros &&
    printer_fw_at_least "$(detect_printer_fw)" 1.1.5.5
}
is_start_print_fast_stop() {
    local custom="$PRINTER_CFG_DIR/custom"
    local klipper_dir="${KLIPPER_DIR:-/usr/share/klipper}"
    if [ "${K2_PRINTER_MODEL:-}" = F021 ]; then
        cmp -s "$klipper_dir/klippy/extras/k2_start_print_fast_stop.py" \
            "$INSTALLER_DIR/features/macros/start_print/k2_start_print_fast_stop.py" &&
        grep -Fxq '[k2_start_print_fast_stop]' "$custom/k2_start_print_fast_stop.cfg" || return 1
    fi
    is_start_print_fast_stop_eligible &&
    [ -e "$custom/k2_start_print_fast_stop.cfg" ] &&
    [ -e "$klipper_dir/klippy/extras/k2_start_print_fast_stop.py" ] &&
    grep -q '^\[include k2_start_print_fast_stop\.cfg\]$' \
        "$custom/main.cfg" 2>/dev/null
}
is_kamp() {
    local custom="$PRINTER_CFG_DIR/custom"
    local main="$custom/main.cfg"
    [ -f "$custom/Line_Purge.cfg" ] &&
    grep -q 'k2-improvements: balance LINE_PURGE retraction before slicer travel' \
        "$custom/Line_Purge.cfg" 2>/dev/null &&
    [ -f "$custom/kamp_settings.cfg" ] &&
    [ -f "$main" ] &&
    grep -q '^\[include kamp_settings\.cfg\]$' "$main" 2>/dev/null &&
    grep -q '^\[include Line_Purge\.cfg\]$' "$main" 2>/dev/null &&
    grep -rEhq '^\[exclude_object\]' "$PRINTER_CFG_DIR" 2>/dev/null
}
is_screws_tilt() {
    if [ "${K2_PRINTER_MODEL:-}" = F021 ]; then
        cmp -s "$PRINTER_CFG_DIR/custom/screws_tilt_adjust.cfg" \
            "$INSTALLER_DIR/features/screws_tilt_adjust/screws_tilt_adjust_standard.cfg" || return 1
    fi
    [ -f "$PRINTER_CFG_DIR/custom/screws_tilt_adjust.cfg" ] &&
    [ -L "$KLIPPER_DIR/klippy/extras/screws_tilt_adjust.py" ] &&
    [ -f "$KLIPPER_DIR/klippy/extras/screws_tilt_adjust.py" ] &&
    grep -Fxq '[include screws_tilt_adjust.cfg]' "$PRINTER_CFG_DIR/custom/main.cfg" 2>/dev/null
}
is_screws_tilt_firmware_restart() {
    is_screws_tilt &&
    [ -f /mnt/UDISK/root/.k2-improvements/installer-state/screws-tilt-firmware-restart-v1 ]
}
is_r3men_bed() {
    [ "${K2_PRINTER_MODEL:-}" != F021 ] || return 1
    grep -qE '^\[thermistor R3men_bed\]' "$PRINTER_CFG_DIR/printer.cfg" 2>/dev/null &&
    grep -qE '^[[:space:]]*sensor_type:[[:space:]]*R3men_bed' "$PRINTER_CFG_DIR/printer.cfg" 2>/dev/null
}
is_obico()         { [ -d /mnt/UDISK/moonraker-obico ]; }
is_secure_auth()   { grep -Fq '# k2-improvements: secure-auth installed' /etc/init.d/dropbear 2>/dev/null; }
check_3do_camera_installable() {
    local source="$INSTALLER_DIR/installer/extras/3do-camera"
    local config="${PRINTER_CFG_DIR:-/mnt/UDISK/printer_data/config}/custom/nozzle_camera_3do.cfg"
    command -v v4l2-ctl >/dev/null || { echo 'Missing v4l2-ctl' >&2; return 1; }
    # A managed controls installation can be refreshed while its camera is offline.
    if [ -L "$config" ] && [ "$(readlink -f "$config")" = "$(readlink -f "$source/nozzle_camera_3do.cfg")" ]; then
        return 0
    fi
    "${K2_PYTHON:-python3}" -B "$source/camera.py" device >/dev/null
}
# Retired experimental catalog entries must never claim a camera install.
is_stock_chamber_camera() { return 1; }

reporting_photos_supported() {
    [ "${K2_PRINTER_MODEL:-}" = F008 ] &&
        [ -f "$INSTALLER_DIR/installer/extras/reporting-photos/manage.py" ] &&
        command -v detect_installed_firmware >/dev/null &&
        [ "$(detect_installed_firmware)" = 1.1.8.0 ]
}

reporting_photos_action() {
    reporting_photos_supported || return 1
    "${K2_PYTHON:-python3}" -B "$INSTALLER_DIR/installer/extras/reporting-photos/manage.py" "$1"
}

is_reporting_photos_blocked() {
    # Skip Python and server hashing on normal, unselected update scans.
    [ "${K2_PRINTER_MODEL:-}" = F008 ] &&
        [ -f /usr/bin/ai_capture ] &&
        head -n 2 /usr/bin/ai_capture | grep -Fxq '# k2-improvements reporting photos v1' &&
        reporting_photos_action check
}

is_3do_camera_controls() {
    local custom="${PRINTER_CFG_DIR:-/mnt/UDISK/printer_data/config}/custom"
    [ -f "$custom/nozzle_camera_3do.cfg" ] &&
    [ -f "$custom/nozzle_camera_video.cfg" ] &&
    [ -f "${KLIPPER_DIR:-/usr/share/klipper}/klippy/extras/k2_nozzle_video.py" ] &&
    grep -Fxq '[include nozzle_camera_video.cfg]' "$custom/main.cfg" &&
    [ -f /mnt/UDISK/bin/nozzle-camera-3do.py ] &&
    [ -f "${KLIPPER_DIR:-/usr/share/klipper}/klippy/extras/k2_camera_command.py" ] &&
    grep -Fxq '[include nozzle_camera_3do.cfg]' "$custom/main.cfg"
}
is_nozzle_camera() {
    [ "${K2_PRINTER_MODEL:-}" != F021 ] || return 1
    local custom="$PRINTER_CFG_DIR/custom"
    local klipper_dir="${KLIPPER_DIR:-/usr/share/klipper}"
    local bridge=gcode_shell_command
    if grep -q '^\[k2_camera_command ' "$custom/nozzle_camera.cfg" 2>/dev/null; then
        bridge=k2_camera_command
    fi
    [ -e "$custom/nozzle_camera.cfg" ] &&
    [ -x /mnt/UDISK/bin/nozzle-camera.sh ] &&
    [ -e "$klipper_dir/klippy/extras/$bridge.py" ] &&
    grep -q '^\[include nozzle_camera\.cfg\]$' "$custom/main.cfg" 2>/dev/null
}
is_skip_setup()    {
    command -v jq >/dev/null 2>&1 &&
        jq -e '.user_info.self_test_sw == 0' \
            /mnt/UDISK/creality/userdata/config/system_config.json \
            >/dev/null 2>&1
}
_axis_twist_removal_check() {
    local base="${INSTALLER_DIR:-${SCRIPT_DIR:-/mnt/UDISK/root/k2-improvements}}"
    "${K2_PYTHON:-python3}" "$base/installer/extras/axis-twist-removal/remove_axis_twist.py" \
        --config-dir "$PRINTER_CFG_DIR" --klipper-dir "${KLIPPER_DIR:-/usr/share/klipper}" \
        "$1" >/dev/null 2>&1
}
has_legacy_axis_twist() {
    _axis_twist_removal_check --legacy-present
}
is_axis_twist_removed() {
    _axis_twist_removal_check --verify-only
}
is_stock_probe() { ! is_cartographer; }
is_prtouch_adaptive_mesh() {
    local custom="$PRINTER_CFG_DIR/custom" extras="${KLIPPER_DIR:-/usr/share/klipper}/klippy/extras"
    local src="$INSTALLER_DIR/installer/extras/prtouch-adaptive-mesh"
    case "${K2_PRINTER_MODEL:-}" in F008|F012) ;; *) return 1 ;; esac
    ! has_cartographer_configuration &&
    cmp -s "$src/k2_prtouch_mesh.py" "$extras/k2_prtouch_mesh.py" &&
    cmp -s "$src/prtouch_adaptive_mesh.cfg" "$custom/prtouch_adaptive_mesh.cfg" &&
    cmp -s "$INSTALLER_DIR/features/prime_tower/prime_tower.py" "$extras/prime_tower.py" &&
    grep -Fxq '[prime_tower]' "$custom/prime_tower.cfg" &&
    grep -Fxq '[include prime_tower.cfg]' "$custom/main.cfg" &&
    grep -Fxq '[include prtouch_adaptive_mesh.cfg]' "$custom/main.cfg" &&
    grep -q '_PRTOUCH_ADAPTIVE_MESH' "$custom/start_print.cfg" &&
    { [ "$K2_PRINTER_MODEL" = F008 ] || grep -q '_PRTOUCH_ADAPTIVE_MESH' "$custom/start_print_pro.cfg"; }
}
is_plate_aware_mesh() {
    local custom="$PRINTER_CFG_DIR/custom"
    local cfg="$custom/plate_aware_mesh.cfg"
    local main="$custom/main.cfg"
    [ -e "$cfg" ] &&
    grep -q '^\[gcode_macro _PLATE_AWARE_MESH\]$' "$cfg" 2>/dev/null &&
    [ -f "$main" ] &&
    grep -q '^\[include plate_aware_mesh\.cfg\]$' "$main" 2>/dev/null
}
is_abort_homing() {
    local klipper_dir="${KLIPPER_DIR:-/usr/share/klipper}"
    grep -q '_handle_force_stop_homing' "$klipper_dir/klippy/webhooks.py" 2>/dev/null &&
    grep -q 'can_force_stop_homing' "$klipper_dir/klippy/webhooks.py" 2>/dev/null
}
is_abort_homing_firmware_restart() {
    is_abort_homing &&
    [ -f /mnt/UDISK/root/.k2-improvements/installer-state/abort-homing-firmware-restart-v1 ]
}
is_save_config_restart() {
    local root_configfile="${HOME:-/mnt/UDISK/root}/klipper/klippy/configfile.py"
    local system_configfile="${KLIPPER_DIR:-/usr/share/klipper}/klippy/configfile.py"
    grep -q "k2_save_config_restart.sh" \
        "$root_configfile" "$system_configfile" 2>/dev/null &&
    grep -q "gcode.request_restart('restart')" \
        "$root_configfile" "$system_configfile" 2>/dev/null
}
is_virtual_sdcard_guard() {
    local root_vsd="${HOME:-/mnt/UDISK/root}/klipper/klippy/extras/virtual_sdcard.py"
    local system_vsd="${KLIPPER_DIR:-/usr/share/klipper}/klippy/extras/virtual_sdcard.py"
    grep -q 'k2-improvements: terminal multipart upload boundary guard' \
        "$root_vsd" "$system_vsd" 2>/dev/null
}
memory_diagnostics_selected() {
    grep -qxF '[include memory_diagnostics.cfg]' \
        "$PRINTER_CFG_DIR/custom/main.cfg" 2>/dev/null
}
memory_management_supported() {
    [ "${K2_PRINTER_MODEL:-}" = F008 ] && [ "$(detect_installed_firmware)" = 1.1.8.0 ]
}

memory_management_selected() {
    [ -d "$MIGRATION_STATE_DIR/memory-management/selected" ]
}

memory_restart_requested() {
    memory_management_supported &&
        { memory_management_selected || [ -d "$MIGRATION_STATE_DIR/clear-page-cache-after-restart" ]; }
}

memory_management_configure() {
    memory_management_supported || return 1
    "${K2_PYTHON:-python3}" -B "$INSTALLER_DIR/features/memory-management/configure.py" \
        "$1" "$PRINTER_CFG_DIR" "$KLIPPER_DIR" "$MIGRATION_STATE_DIR/memory-management"
}

is_memory_management() {
    memory_management_selected && memory_management_configure check
}

is_memory_diagnostics() {
    local klipper_dir="${KLIPPER_DIR:-${HOME:-/mnt/UDISK/root}/klipper}"
    [ -e "$PRINTER_CFG_DIR/custom/memory_diagnostics.cfg" ] &&
    [ -e "$klipper_dir/klippy/extras/memory_diagnostics.py" ] &&
    memory_diagnostics_selected
}
is_better_init()   { [ -f /etc/profile.d/better-init.sh ]; }

is_surface_wrap()  { grep -q 'surface-selection wrapper' "$PRINTER_CFG_DIR/custom/start_print.cfg" 2>/dev/null; }
is_carto_macros() {
    [ -f "$PRINTER_CFG_DIR/custom/cartographer_macros.cfg" ] &&
    grep -Fxq '[include cartographer_macros.cfg]' "$PRINTER_CFG_DIR/custom/main.cfg" 2>/dev/null
}
has_settings_ui_overlay() {
    local marker version
    marker="${FLUIDD_DIR:-/usr/share/fluidd}/k2-ui-overlay-support.txt"
    version=$(cat "$marker" 2>/dev/null) || return 1
    case "$version" in
        ''|*[!0-9]*) return 1 ;;
    esac
    [ "$version" -ge "${1:-3}" ]
}
is_global_touch_offsets() {
    local custom="$PRINTER_CFG_DIR/custom"
    local editor="${KLIPPER_DIR:-${HOME:-/mnt/UDISK/root}/klipper}/klippy/extras/k2_cartographer_offset_editor.py"
    [ -e "$custom/global_touch_offsets.cfg" ] &&
    grep -q '^\[include global_touch_offsets\.cfg\]$' "$custom/main.cfg" 2>/dev/null &&
    [ -e "$editor" ] &&
    has_settings_ui_overlay
}
is_global_prtouch_offsets() {
    local custom="$PRINTER_CFG_DIR/custom"
    local extras="${KLIPPER_DIR:-${HOME:-/mnt/UDISK/root}/klipper}/klippy/extras"
    is_stock_probe &&
    [ -e "$custom/global_prtouch_offsets.cfg" ] &&
    [ -e "$extras/k2_prtouch_global_z.py" ] &&
    [ -e "$extras/k2_prtouch_touchscreen.py" ] &&
    grep -q '^\[include global_prtouch_offsets\.cfg\]$' "$custom/main.cfg" 2>/dev/null &&
    grep -q '^\[include prtouch_touchscreen\.cfg\]$' "$custom/main.cfg" 2>/dev/null &&
    grep -q 'K2_PRTOUCH_GLOBAL_Z_APPLY' "$custom/start_print.cfg" 2>/dev/null &&
    has_settings_ui_overlay 8
}
is_material_z_offsets() {
    local custom="$PRINTER_CFG_DIR/custom"
    local editor="${KLIPPER_DIR:-${HOME:-/mnt/UDISK/root}/klipper}/klippy/extras/k2_material_z_offset_editor.py"
    [ -e "$custom/material_z_offsets.cfg" ] &&
    grep -q '^\[include material_z_offsets\.cfg\]$' "$custom/main.cfg" 2>/dev/null &&
    grep -q 'K2_MATERIAL_Z_APPLY' "$custom/start_print.cfg" 2>/dev/null &&
    [ -e "$editor" ] &&
    has_settings_ui_overlay
}
is_carto_plate_workflow() { is_carto_macros && is_surface_wrap; }
is_carto_offset_set() { is_cartographer; }  # always "set" if cartographer is installed (some value is always there)
is_motor_guard()   { grep -q 'motor-state-guard' "$PRINTER_CFG_DIR/custom/start_print.cfg" 2>/dev/null; }

# Returns a human label for the currently-installed cartographer offset preset.
# Echoes a recognized mount profile, a custom X/Y label, or no Cartographer.
detect_carto_offset_label() {
    local cfg="$PRINTER_CFG_DIR/custom/cartographer.cfg"
    local overrides="$PRINTER_CFG_DIR/custom/overrides.cfg"
    [ -f "$cfg" ] || { echo "(no cartographer)"; return; }

    # cartographer.cfg supplies the baseline; matching keys in overrides.cfg
    # are included later and therefore represent the effective values.
    local x=$(awk '/^\[cartographer\]/{f=1; next} f && /^\[/ {f=0} f && /^[ \t]*x_offset[ \t]*:/ {sub(/^[^:]*:[ \t]*/, ""); sub(/[ \t]*#.*$/, ""); print; exit}' "$cfg")
    local y=$(awk '/^\[cartographer\]/{f=1; next} f && /^\[/ {f=0} f && /^[ \t]*y_offset[ \t]*:/ {sub(/^[^:]*:[ \t]*/, ""); sub(/[ \t]*#.*$/, ""); print; exit}' "$cfg")
    if [ -f "$overrides" ]; then
        local override_x=$(awk '/^\[cartographer\]/{f=1; next} f && /^\[/ {f=0} f && /^[ \t]*x_offset[ \t]*:/ {sub(/^[^:]*:[ \t]*/, ""); sub(/[ \t]*#.*$/, ""); print; exit}' "$overrides")
        local override_y=$(awk '/^\[cartographer\]/{f=1; next} f && /^\[/ {f=0} f && /^[ \t]*y_offset[ \t]*:/ {sub(/^[^:]*:[ \t]*/, ""); sub(/[ \t]*#.*$/, ""); print; exit}' "$overrides")
        [ -n "$override_x" ] && x="$override_x"
        [ -n "$override_y" ] && y="$override_y"
    fi
    case "${x:-?} ${y:-?}" in
        "0 -15") echo "Stranula (x=0 y=-15)" ;;
        "0 36")  echo "JimmyV legacy (x=0 y=36)" ;;
        "0 12")  echo "JimmyV final no 3DO (x=0 y=12)" ;;
        "0 17")  echo "JimmyV final 3DO (x=0 y=17)" ;;
        *)        echo "custom (x=${x:-?} y=${y:-?})" ;;
    esac
}
is_homing_hasattr() { grep -q "hasattr.*get_suspended_det_status" "$KLIPPER_DIR/klippy/extras/homing.py" 2>/dev/null; }
is_prtouch_clean() { ! grep -q '^#\*# \[prtouch_v3\]$' "$PRINTER_CFG_DIR/printer.cfg" 2>/dev/null; }

# Shared essentials installed by both recommended setup paths.
is_essentials_core() {
    is_entware &&
    is_better_root &&
    is_better_init &&
    is_skip_setup &&
    is_moonraker &&
    is_fluidd &&
    is_screws_tilt &&
    is_abort_homing &&
    is_save_config_restart &&
    is_virtual_sdcard_guard &&
    is_macros
}

# Human-readable setup selected through the recommended installers.
detect_install_profile() {
    if has_cartographer_configuration; then
        if cartographer_core_ready && is_cartographer_registered && is_essentials_core; then
            echo "Cartographer"
        else
            echo "Cartographer (incomplete)"
        fi
    elif is_essentials_core; then
        echo "stock probe / no-Cartographer"
    else
        echo "not installed / incomplete"
    fi
}

# Pretty-print a feature's status. Args: label, detector_function_name
status_line() {
    local label="$1"
    local fn="$2"
    if "$fn"; then
        printf '  %-43s %s\n' "$label" "$(state_installed)"
    else
        printf '  %-43s %s\n' "$label" "$(state_not_installed)"
    fi
}
