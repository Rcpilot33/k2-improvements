#!/bin/sh
# Installer update tracking, migration planning, and direct repair actions.

MIGRATION_STATE_DIR="${MIGRATION_STATE_DIR:-/mnt/UDISK/root/.k2-improvements/installer-state/updater}"
MIGRATION_COMPLETED="$MIGRATION_STATE_DIR/completed-migrations"
MIGRATION_INITIALIZED="$MIGRATION_STATE_DIR/initialized"
MIGRATION_LAST_PULL="$MIGRATION_STATE_DIR/last-pull"
MIGRATION_INSTALLED_SNAPSHOT="$MIGRATION_STATE_DIR/installed-before-update"
REPOSITORY_RECOVERY_ROOT="${REPOSITORY_RECOVERY_ROOT:-/mnt/UDISK/root/.k2-improvements/repository-recovery}"

migration_component_label() {
    case "$1" in
        menu-command) echo 'SSH menu command (k2)' ;;
        moonraker-source) echo 'Moonraker maintained K2 fork' ;;
        cartographer) echo 'Cartographer' ;;
        cartographer-bridge) echo 'Cartographer USB bridge' ;;
        cartographer-preparation|cartographer-registration) echo 'Cartographer pre-print preparation' ;;
        macros) echo 'Macros (START_PRINT / M191 / bed mesh)' ;;
        save-config-restart) echo 'SAVE_CONFIG restart protection' ;;
        virtual-sdcard-guard) echo 'Virtual SD-card upload guard' ;;
        memory-diagnostics) echo 'Memory diagnostics' ;;
        memory-management) echo 'Memory management' ;;
        abort_homing) echo 'Abort Homing' ;;
        screws_tilt_adjust) echo 'Screws Tilt Adjust' ;;
        kamp-adaptive-purge) echo 'KAMP adaptive purge' ;;
        r3men-bed) echo 'R3MEN bed thermistor profile' ;;
        axis-twist-removal) echo 'Remove legacy Axis Twist / restore stock probing' ;;
        cartographer-plate-workflow) echo 'Cartographer plate workflow' ;;
        global-touch-offsets) echo 'Global Carto Z Offsets' ;;
        global-prtouch-offsets) echo 'Global No-Carto Z Offsets' ;;
        material-z-offsets) echo 'Material Z Offsets' ;;
        plate-aware-mesh) echo 'Plate-aware saved meshes' ;;
        prtouch-adaptive-mesh) echo 'PR Touch adaptive mesh' ;;
        nozzle-camera) echo 'Stock nozzle camera stream' ;;
        3do-camera) echo '3DO nozzle camera controls' ;;
        stock-chamber-camera) echo 'Stock Chamber Camera Optimization' ;;
        reporting-photos) echo 'Automatic reporting photo blocking' ;;
        nozzle-usb-cartographer) echo 'Nozzle-camera AI / USB protection' ;;
        nozzle-camera-mount-compatibility) echo 'Remove stock camera from JimmyV mount' ;;
        fluidd) echo 'Fluidd settings dialogs and K2 device cards' ;;
        better-init) echo 'Improved Init service management' ;;
        start-print-fast-stop) echo 'START_PRINT Fast Stop (firmware 1.1.5.5+)' ;;
        *) echo "$1" ;;
    esac
}

migration_component_installed() {
    case "$1" in
        menu-command) is_menu_command ;;
        moonraker-source)
            python3 "$INSTALLER_DIR/features/moonraker/source.py" \
                "${HOME:-/mnt/UDISK/root}/moonraker" --check
            ;;
        cartographer)
            if [ "${K2_PRINTER_MODEL:-}" = F021 ]; then
                is_cartographer_setup_complete
            else
                is_cartographer
            fi ;;
        cartographer-preparation) is_cartographer_preparation ;;
        macros) is_macros ;;
        save-config-restart) is_save_config_restart ;;
        virtual-sdcard-guard) is_virtual_sdcard_guard ;;
        memory-diagnostics) is_memory_diagnostics ;;
        memory-management) is_memory_management ;;
        abort_homing) is_abort_homing ;;
        screws_tilt_adjust) is_screws_tilt ;;
        kamp-adaptive-purge) is_kamp ;;
        r3men-bed) is_r3men_bed ;;
        axis-twist-removal) is_axis_twist_removed ;;
        cartographer-plate-workflow) is_carto_plate_workflow ;;
        global-touch-offsets) is_global_touch_offsets ;;
        global-prtouch-offsets) is_global_prtouch_offsets ;;
        material-z-offsets) is_material_z_offsets ;;
        plate-aware-mesh) is_plate_aware_mesh ;;
        prtouch-adaptive-mesh) is_prtouch_adaptive_mesh ;;
        nozzle-camera) is_nozzle_camera ;;
        3do-camera) is_3do_camera_controls ;;
        stock-chamber-camera) is_stock_chamber_camera ;;
        reporting-photos) is_reporting_photos_blocked ;;
        nozzle-usb-cartographer) is_nozzle_usb_cartographer ;;
        nozzle-camera-mount-compatibility) is_nozzle_camera_mount_compatible ;;
        fluidd) is_fluidd ;;
        better-init) is_better_init ;;
        start-print-fast-stop) is_start_print_fast_stop ;;
        *) return 1 ;;
    esac
}

migration_model_compatible() {
    case "$1" in
        cartographer-preparation|cartographer-registration)
            case "${K2_PRINTER_MODEL:-}" in F008|F012|F021) ;; *) return 1 ;; esac ;;
    esac
    case "${K2_PRINTER_MODEL:-}:$1" in
        F021:r3men-bed|F021:nozzle-camera|F021:nozzle-camera-mount-compatibility|F021:nozzle-usb-cartographer|F021:prtouch-adaptive-mesh) return 1 ;;
    esac
    return 0
}

migration_component_applicable() {
    migration_model_compatible "$1" || return 1
    if [ "$1" = prtouch-adaptive-mesh ]; then
        case "${K2_PRINTER_MODEL:-}" in F008|F012) ;; *) return 1 ;; esac
        ! has_cartographer_configuration || return 1
    fi
    if [ "$1" = cartographer-preparation ]; then
        cartographer_core_ready || return 1
        # After a failed restart the files can exist without a live helper.
        [ -e "$MIGRATION_STATE_DIR/cartographer-preparation-pending" ] || ! is_cartographer_preparation
        return
    fi
    if [ "$1" = menu-command ]; then
        case "${K2_PRINTER_MODEL:-}" in F008|F012|F021) ;; *) return 1 ;; esac
        [ "${INSTALLER_DIR:-}" = /mnt/UDISK/root/k2-improvements ] && ! is_menu_command
        return
    fi
    # Only the exact installed guard proves opt-in. Ignore old snapshots.
    if [ "$1" = reporting-photos ]; then
        is_reporting_photos_blocked 2>/dev/null
        return
    fi
    if [ "$1" = memory-management ]; then
        memory_restart_requested
        return
    fi
    # A stale snapshot must not reactivate a removed diagnostic recorder.
    if [ "$1" = memory-diagnostics ]; then
        case "${K2_PRINTER_MODEL:-}" in
            F008|F012) memory_diagnostics_selected; return ;;
            *) return 1 ;;
        esac
    fi
    # Uninstall is an explicit Extras choice, never a recommended repair.
    # Keep its catalog ID only to record successful, user-requested removal.
    [ "$1" != axis-twist-removal ] || return 1
    [ "$1" != stock-chamber-camera ] || return 1
    if [ "$1" = global-prtouch-offsets ] && is_cartographer; then
        return 1
    fi
    if [ "$1" = nozzle-camera ] && ! is_stock_nozzle_camera_available; then return 1; fi
    if [ "$1" = nozzle-camera-mount-compatibility ]; then
        _load_stock_nozzle_camera_helpers &&
            stock_nozzle_camera_is_jimmyv && stock_nozzle_camera_present
        return
    fi
    # A pre-update snapshot must never override the firmware safety gate.
    if [ "$1" = start-print-fast-stop ]; then
        is_start_print_fast_stop_eligible
        return
    fi
    # Reuse the maintained-fork probe within this pending scan only.
    if [ "$1" = moonraker-source ] && [ "${moonraker_verified:-unknown}" != unknown ]; then
        [ "$moonraker_verified" != yes ] || return 0
    else
        migration_component_installed "$1" 2>/dev/null && return 0
    fi
    migration_component_present "$1" 2>/dev/null && return 0
    [ -f "$MIGRATION_INSTALLED_SNAPSHOT" ] &&
        grep -qxF "$1" "$MIGRATION_INSTALLED_SNAPSHOT" 2>/dev/null
}

# Presence is intentionally less strict than the normal status detectors. An
# older or partially installed component must be offered for repair rather
# than disappearing from the update plan because a new detector expects files
# that only the repair will install.
migration_component_present() {
    local custom configfile
    custom="$PRINTER_CFG_DIR/custom"
    case "$1" in
        moonraker-source) is_managed_moonraker ;;
        cartographer)
            [ -f "$custom/cartographer.cfg" ] ||
                grep -q '^\[cartographer\]' "$PRINTER_CFG_DIR/printer.cfg" 2>/dev/null
            ;;
        macros)
            [ -e "$custom/start_print.cfg" ] || [ -e "$custom/m191.cfg" ]
            ;;
        save-config-restart)
            configfile="${HOME:-/mnt/UDISK/root}/klipper/klippy/configfile.py"
            [ -L "$configfile" ] &&
                readlink "$configfile" 2>/dev/null | grep -q 'save-config-restart'
            ;;
        virtual-sdcard-guard)
            grep -q 'k2-improvements: terminal multipart upload boundary guard' \
                "${KLIPPER_DIR:-/usr/share/klipper}/klippy/extras/virtual_sdcard.py" \
                2>/dev/null || is_macros || is_cartographer
            ;;
        abort_homing)
            grep -Eq 'force_stop_homing|can_force_stop_homing' \
                "${KLIPPER_DIR:-/usr/share/klipper}/klippy/webhooks.py" 2>/dev/null
            ;;
        screws_tilt_adjust)
            [ -e "$custom/screws_tilt_adjust.cfg" ]
            ;;
        kamp-adaptive-purge)
            [ -f "$custom/Line_Purge.cfg" ] || [ -f "$custom/kamp_settings.cfg" ]
            ;;
        r3men-bed)
            grep -q 'R3men_bed' "$PRINTER_CFG_DIR/printer.cfg" 2>/dev/null
            ;;
        axis-twist-removal)
            has_legacy_axis_twist
            ;;
        cartographer-plate-workflow)
            grep -q 'surface-selection wrapper' "$custom/start_print.cfg" 2>/dev/null
            ;;
        global-touch-offsets)
            [ -e "$custom/global_touch_offsets.cfg" ]
            ;;
        global-prtouch-offsets)
            [ -e "$custom/global_prtouch_offsets.cfg" ]
            ;;
        material-z-offsets)
            [ -e "$custom/material_z_offsets.cfg" ]
            ;;
        plate-aware-mesh)
            [ -e "$custom/plate_aware_mesh.cfg" ]
            ;;
        prtouch-adaptive-mesh)
            grep -Fxq '[include prtouch_adaptive_mesh.cfg]' "$custom/main.cfg" 2>/dev/null
            ;;
        3do-camera)
            [ -e "$custom/nozzle_camera_3do.cfg" ] || [ -L "$custom/nozzle_camera_3do.cfg" ]
            ;;
        nozzle-camera)
            [ -e "$custom/nozzle_camera.cfg" ] ||
                [ -e /mnt/UDISK/bin/nozzle-camera.sh ]
            ;;
        nozzle-usb-cartographer)
            [ -e "$custom/k2_nozzle_camera_guard.cfg" ]
            ;;
        better-init)
            [ -e /etc/profile.d/better-init.sh ] ||
                [ -e /mnt/UDISK/bin/supervisorctl ]
            ;;
        start-print-fast-stop)
            is_start_print_fast_stop_eligible
            ;;
        *) return 1 ;;
    esac
}

migration_capture_installed_components() {
    local temporary component
    mkdir -p "$MIGRATION_STATE_DIR"
    temporary="$MIGRATION_STATE_DIR/.installed.$$"
    : > "$temporary"
    for component in cartographer save-config-restart virtual-sdcard-guard abort_homing \
        screws_tilt_adjust macros r3men-bed kamp-adaptive-purge \
        cartographer-plate-workflow global-touch-offsets global-prtouch-offsets material-z-offsets plate-aware-mesh nozzle-camera 3do-camera nozzle-usb-cartographer fluidd better-init start-print-fast-stop prtouch-adaptive-mesh; do
        if migration_component_installed "$component" 2>/dev/null ||
           migration_component_present "$component" 2>/dev/null; then
            printf '%s\n' "$component" >> "$temporary"
        fi
    done
    migration_write_atomic "$MIGRATION_INSTALLED_SNAPSHOT" "$temporary"
}

migration_is_complete() {
    [ -f "$MIGRATION_COMPLETED" ] && grep -qxF "$1" "$MIGRATION_COMPLETED" 2>/dev/null
}

migration_pending_entries() {
    local id component detector reason applicable_components inapplicable_components usb_verified moonraker_verified
    # Read completion state once and discard acknowledged entries before any
    # installation probes. Most menu redraws have no outstanding migrations.
    # A missing/unreadable completion file still means nothing is acknowledged.
    migration_catalog | awk -F '|' -v completed_file="$MIGRATION_COMPLETED" '
        BEGIN {
            while ((getline id < completed_file) > 0)
                completed[id] = 1
            close(completed_file)
        }
        # v8 replaces the old package in one verified action.
        $2 == "memory-management" && $1 ~ /^k2-plus-memory-.*-v[1-7]$/ { next }
        $1 != "" && !($1 in completed)
    ' | {
        applicable_components='|'
        inapplicable_components='|'
        usb_verified=unknown
        moonraker_verified=unknown
        while IFS='|' read -r id component detector reason; do
            [ -n "$id" ] || continue
            # Older direct installs may have correct files but no updater receipt.
            # Verify only these released migrations without touching printer state.
            # Never auto-suppress future migrations or a partial installation.
            case "$id" in
                moonraker-maintained-fork-v1)
                    # Fresh installs already select the maintained fork. Verify
                    # the checkout before offering this source-only migration;
                    # keep future Moonraker migrations independent of this one.
                    if migration_component_installed moonraker-source 2>/dev/null; then
                        moonraker_verified=yes
                        continue
                    fi
                    moonraker_verified=no
                    ;;
                nozzle-usb-cartographer-protection-v1|nozzle-usb-cartographer-boot-dependencies-v2)
                    if [ "$usb_verified" = unknown ]; then
                        usb_verified=no
                        if [ -n "${INSTALLER_DIR:-}" ] &&
                           [ -f "$INSTALLER_DIR/installer/extras/nozzle-usb-cartographer/verify_install.py" ] &&
                           "${K2_PYTHON:-python3}" -B "$INSTALLER_DIR/installer/extras/nozzle-usb-cartographer/verify_install.py" 2>/dev/null; then
                            usb_verified=yes
                        fi
                    fi
                    [ "$usb_verified" != yes ] || continue
                    ;;
            esac
            # Cache positive AND negative applicability only within this scan.
            # The next scan must see installs, repairs and firmware-gate changes.
            case "$applicable_components" in
                *"|$component|"*) ;;
                *)
                    case "$inapplicable_components" in
                        *"|$component|"*) continue ;;
                    esac
                    if migration_component_applicable "$component"; then
                        applicable_components="$applicable_components$component|"
                    else
                        inapplicable_components="$inapplicable_components$component|"
                        continue
                    fi
                    ;;
            esac
            printf '%s|%s|%s\n' "$id" "$component" "$reason"
        done
    }
}

migration_pending_components() {
    # Install Fluidd before the macros and editors that require its settings API.
    migration_pending_entries | awk -F '|' '
        NF >= 2 { pending[$2] = 1 }
        END {
            count = split("moonraker-source fluidd cartographer cartographer-preparation save-config-restart virtual-sdcard-guard memory-diagnostics abort_homing " \
                "screws_tilt_adjust macros r3men-bed kamp-adaptive-purge " \
                "cartographer-plate-workflow global-touch-offsets global-prtouch-offsets " \
                "material-z-offsets plate-aware-mesh prtouch-adaptive-mesh nozzle-camera 3do-camera nozzle-camera-mount-compatibility nozzle-usb-cartographer better-init " \
                "stock-chamber-camera reporting-photos start-print-fast-stop memory-management menu-command", components, " ")
            for (i = 1; i <= count; i++)
                if (components[i] in pending)
                    print components[i]
        }
    '
}

migration_has_pending() {
    [ -n "$(migration_pending_components)" ]
}

migration_pending_component_count() {
    migration_pending_components | awk 'NF { count++ } END { print count + 0 }'
}

migration_write_atomic() {
    local target source
    target="$1"
    source="$2"
    mkdir -p "$MIGRATION_STATE_DIR"
    mv -f "$source" "$target"
}

migration_mark_component_current() {
    local component temporary
    component="$1"
    case "$component" in
        prtouch-adaptive-mesh)
            python3 "$INSTALLER_DIR/installer/migrations/verify_ota_runtime.py" --prtouch-mesh || return 1
            python3 "$INSTALLER_DIR/installer/migrations/verify_fluidd_layout.py" "$component" || return 1
            ;;
        cartographer-preparation|cartographer-registration)
            is_cartographer_preparation &&
                python3 "$INSTALLER_DIR/installer/migrations/verify_ota_runtime.py" --preparation || {
                    warn 'Cartographer preparation verification failed. Retry the repair before printing.'
                    return 1
                }
            # Full registration installs this same helper. Record the repair
            # only after it has also passed the live check.
            component=cartographer-preparation
            ;;
    esac
    case " ${OTA_OPTIONS:-} " in
        *" $component "*) ota_option_ready "$component" && ota_record_option "$component" || return 1 ;;
    esac
    # Both full setup paths and individual installs use the feature name.
    # Verify the installed source before recording the source migrations.
    if [ "$component" = moonraker ]; then component=moonraker-source; fi
    # Components without catalog entries have nothing to acknowledge. Their
    # successful install must not produce a false incomplete-update warning.
    if ! migration_catalog | awk -F'|' -v component="$component" \
        '$2 == component { found=1 } END { exit !found }'; then
        return 0
    fi
    if ! migration_component_installed "$component" 2>/dev/null; then
        warn "$(migration_component_label "$component") still appears incomplete; leaving its update pending"
        return 1
    fi
    mkdir -p "$MIGRATION_STATE_DIR"
    temporary="$MIGRATION_STATE_DIR/.completed.$$"
    {
        [ -f "$MIGRATION_COMPLETED" ] && cat "$MIGRATION_COMPLETED"
        migration_catalog | awk -F'|' -v component="$component" '$2 == component { print $1 }'
    } | awk 'NF && !seen[$0]++' > "$temporary"
    migration_write_atomic "$MIGRATION_COMPLETED" "$temporary" || return 1
    if [ "$component" = cartographer-preparation ]; then
        rm -f "$MIGRATION_STATE_DIR/cartographer-preparation-pending" || return 1
    fi
    # Cartographer installs these protections itself. Record their migrations
    # only after the parent install/restart succeeded and each detector passes.
    if [ "$component" = cartographer ]; then
        local dependency dependency_failed=0
        for dependency in save-config-restart virtual-sdcard-guard; do
            migration_mark_component_current "$dependency" || dependency_failed=1
        done
        [ "$dependency_failed" -eq 0 ] || return 1
    fi
    # The macros installer also installs the firmware-gated START_PRINT bridge.
    # A fresh macros installation should not immediately offer that migration.
    if [ "$component" = macros ] && \
       migration_component_installed start-print-fast-stop 2>/dev/null; then
        migration_mark_component_current start-print-fast-stop || return 1
    fi
}

migration_print_details() {
    local component
    clear
    ui_heading 'WHY THESE UPDATES ARE RECOMMENDED'
    printf '\n'
    migration_pending_components | while IFS= read -r component; do
        [ -n "$component" ] || continue
        printf '%s\n' "$(migration_component_label "$component")"
        migration_pending_entries | awk -F'|' -v component="$component" \
            '$2 == component { printf "  - %s\n", $3 }'
        printf '\n'
    done
    press_enter
}

migration_print_state_summary() {
    local old new branch
    if [ -f "$MIGRATION_LAST_PULL" ]; then
        IFS='|' read -r old new branch < "$MIGRATION_LAST_PULL"
        printf ' Last update: %s -> %s\n' "${old:-unknown}" "${new:-unknown}"
        printf ' Branch     : %s\n\n' "${branch:-unknown}"
        migration_print_firmware_notice "$old" "$new"
    fi
}

# Firmware bundles are installer-only updates, not repair migrations. Report
# their availability without marking a probe flashed or requesting a restart.
migration_print_firmware_notice() {
    local old new changed
    old="$1"
    new="$2"
    [ -n "$old" ] && [ -n "$new" ] && [ "$old" != "$new" ] || return 0
    changed=$(git -C "$INSTALLER_DIR" diff --name-only "$old" "$new" -- \
        features/cartographer/firmware/flash.py \
        installer/menus/carto_fw.sh \
        features/cartographer/firmware/firmware/ \
        features/cartographer/firmware/dfu/firmware/ \
        features/cartographer/firmware/dfu/recover.sh \
        2>/dev/null) || return 0
    [ -n "$changed" ] || return 0
    printf '%s\n' 'Recommended Cartographer firmware: V4 6.2.0 and V3 6.1.0 Full / Lite.'
    printf '%s\n' 'V4 6.0.0 and V3 5.1.0 remain available as legacy rollback choices.'
    printf '%s\n' 'The flasher offers 6.3.0 Full or Lite when it detects the onboard V4.2 accelerometer.'
    printf '%s\n' 'V4 DFU recovery now offers combined 6.2.0 Full and Lite images.'
    printf '%s\n' 'V3 DFU recovery offers combined 6.1.0 Full and Lite images.'
    printf '%s\n' 'Open Cartographer tools for normal USB / Katapult flashing or DFU recovery.'
    printf '%s\n' 'Normal flashing checks/prepares the audited plugin before USB/Katapult entry without enabling Cartographer.'
    printf '%s\n' 'Updating the firmware bundle does not flash the probe or request a printer restart.'
    printf '%s\n\n' 'After flashing: protected firmware restart, then Scan and Touch calibration.'
}

printer_activity_state() {
    . "$INSTALLER_DIR/scripts/stock_nozzle_camera.sh"
    k2_print_activity_state
}

migration_require_idle() {
    local state
    state=$(printer_activity_state)
    case "$state" in
        printing|paused)
            warn "cannot update or repair components while the printer is $state"
            press_enter
            return 1
            ;;
        unknown)
            warn 'could not confirm printer activity through Moonraker.'
            if ! confirm 'Continue only if the printer is idle?'; then return 1; fi
            ;;
    esac
    return 0
}

migration_repair_component() {
    if [ "$1" = axis-twist-removal ]; then
        warn 'ATC removal is optional; use Optional extras -> Remove legacy Axis Twist'
        return 1
    fi
    local component pwd_home script
    component="$1"
    pwd_home=$(awk -F: '$1=="root"{print $6}' /etc/passwd)
    [ -n "$pwd_home" ] || pwd_home="${HOME:-/mnt/UDISK/root}"
    [ -n "$pwd_home" ] || pwd_home=/mnt/UDISK/root

    migration_model_compatible "$component" || return 1
    case "$component" in
        menu-command)
            [ "$INSTALLER_DIR" = /mnt/UDISK/root/k2-improvements ] &&
                install_menu_command "${K2_PRINTER_MODEL:-}"
            ;;
        cartographer-preparation|cartographer-registration)
            cartographer_core_ready || return 1
            mkdir -p "$MIGRATION_STATE_DIR" || return 1
            touch "$MIGRATION_STATE_DIR/cartographer-preparation-pending" || return 1
            if [ "$component" = cartographer-preparation ]; then
                HOME="$pwd_home" sh "$INSTALLER_DIR/features/cartographer/install_prtouch_version_compat.sh" --no-restart
            else
                HOME="$pwd_home" K2_DEFER_FIRMWARE_RESTART=1 sh "$INSTALLER_DIR/features/cartographer/register.sh"
            fi
            ;;
        skip-setup|prtouch-cleanup)
            case "$component" in
                skip-setup) script=features/skip-setup/install.sh ;;
                prtouch-cleanup) script=installer/extras/prtouch-cleanup/install.sh ;;
            esac
            HOME="$pwd_home" K2_DEFER_FIRMWARE_RESTART=1 sh "$INSTALLER_DIR/$script"
            ;;
        moonraker-service)
            HOME="$pwd_home" sh "$INSTALLER_DIR/features/moonraker/install.sh" --restore-service
            ;;
        moonraker-source)
            HOME="$pwd_home" python3 "$INSTALLER_DIR/features/moonraker/source.py" \
                "$pwd_home/moonraker" --migrate
            ;;
        cartographer-bridge)
            [ "${OTA_REVIEW_ACTIVE:-0}" = 1 ] && [ "${K2_OTA_ACTIVITY_CONFIRM:-0}" = 1 ] &&
                ota_bridge_missing || return 1
            touch "$MIGRATION_STATE_DIR/ota-bridge-pending" || return 1
            "${K2_PYTHON:-python3}" -IBS -u "$INSTALLER_DIR/installer/kernel_slots.py" \
                ota-bridge "$(detect_installed_firmware)" cartographer || return 1
            rm -f "$MIGRATION_STATE_DIR/ota-bridge-pending"
            ;;
        cartographer)
            HOME="$pwd_home" K2_DEFER_FIRMWARE_RESTART=1 K2_KEEP_CARTOGRAPHER_CONFIG="${OTA_REVIEW_ACTIVE:-0}" \
                sh "$INSTALLER_DIR/features/cartographer/install.sh"
            ;;
        macros)
            HOME="$pwd_home" K2_DEFER_FIRMWARE_RESTART=1 K2_KEEP_M191_SETTINGS="${OTA_REVIEW_ACTIVE:-0}" \
                sh "$INSTALLER_DIR/features/macros/install.sh"
            ;;
        save-config-restart)
            HOME="$pwd_home" K2_DEFER_FIRMWARE_RESTART=1 \
                sh "$INSTALLER_DIR/features/save-config-restart/install.sh"
            ;;
        virtual-sdcard-guard)
            HOME="$pwd_home" K2_DEFER_FIRMWARE_RESTART=1 \
                sh "$INSTALLER_DIR/features/virtual-sdcard-guard/install.sh"
            ;;
        memory-management)
            memory_restart_requested || return 1
            if [ "${OTA_REVIEW_ACTIVE:-0}" = 1 ] && [ "${K2_OTA_ACTIVITY_CONFIRM:-0}" = 1 ]; then
                memory_management_configure ota-install
            else
                memory_management_configure install
            fi
            ;;
        memory-diagnostics)
            # OTA recovery has its own saved opt-in list and can restore missing files.
            case "${K2_PRINTER_MODEL:-}" in F008|F012) ;; *) return 1 ;; esac
            if [ "${OTA_REVIEW_ACTIVE:-0}" != 1 ]; then
                memory_diagnostics_selected || return 1
            fi
            HOME="$pwd_home" K2_DEFER_FIRMWARE_RESTART=1 \
                sh "$INSTALLER_DIR/features/memory-diagnostics/install.sh"
            ;;
        abort_homing)
            HOME="$pwd_home" K2_DEFER_FIRMWARE_RESTART=1 \
                sh "$INSTALLER_DIR/features/abort_homing/install.sh"
            ;;
        screws_tilt_adjust)
            HOME="$pwd_home" K2_DEFER_FIRMWARE_RESTART=1 \
                sh "$INSTALLER_DIR/features/screws_tilt_adjust/install.sh"
            ;;
        kamp-adaptive-purge)
            # Older releases explicitly invited direct edits to
            # custom/kamp_settings.cfg. Save those effective values in the
            # durable overrides file before the legacy installer replaces it.
            HOME="$pwd_home" python3 \
                "$INSTALLER_DIR/installer/migrations/preserve_kamp_settings.py" \
                "$pwd_home/printer_data/config/custom/kamp_settings.cfg" \
                "$pwd_home/printer_data/config/custom/overrides.cfg" &&
            HOME="$pwd_home" python3 "$INSTALLER_DIR/scripts/ensure_included.py" \
                "$pwd_home/printer_data/config/custom/main.cfg" overrides.cfg &&
            HOME="$pwd_home" K2_DEFER_FIRMWARE_RESTART=1 \
                sh "$INSTALLER_DIR/installer/extras/kamp-adaptive-purge/install.sh"
            ;;
        r3men-bed)
            HOME="$pwd_home" K2_DEFER_FIRMWARE_RESTART=1 \
                sh "$INSTALLER_DIR/features/r3men-bed/install.sh"
            ;;
        cartographer-plate-workflow)
            HOME="$pwd_home" K2_DEFER_FIRMWARE_RESTART=1 \
                sh "$INSTALLER_DIR/installer/extras/cartographer-macros/install.sh" \
                    --show-plate-selectors &&
            HOME="$pwd_home" K2_DEFER_FIRMWARE_RESTART=1 \
                sh "$INSTALLER_DIR/installer/extras/surface-selection-wrapper/install.sh"
            ;;
        global-touch-offsets)
            HOME="$pwd_home" K2_DEFER_FIRMWARE_RESTART=1 \
                sh "$INSTALLER_DIR/installer/extras/global-touch-offsets/install.sh"
            ;;
        global-prtouch-offsets)
            HOME="$pwd_home" K2_DEFER_FIRMWARE_RESTART=1 \
                sh "$INSTALLER_DIR/installer/extras/global-prtouch-offsets/install.sh"
            ;;
        material-z-offsets)
            HOME="$pwd_home" K2_DEFER_FIRMWARE_RESTART=1 \
                sh "$INSTALLER_DIR/installer/extras/material-z-offsets/install.sh"
            ;;
        plate-aware-mesh)
            HOME="$pwd_home" K2_DEFER_FIRMWARE_RESTART=1 \
                sh "$INSTALLER_DIR/installer/extras/plate-aware-mesh/install.sh" --no-restart
            ;;
        prtouch-adaptive-mesh)
            ! has_cartographer_configuration || return 1
            HOME="$pwd_home" K2_DEFER_FIRMWARE_RESTART=1 K2_ADAPTIVE_OTA="${OTA_REVIEW_ACTIVE:-0}" \
                sh "$INSTALLER_DIR/installer/extras/prtouch-adaptive-mesh/install.sh"
            ;;
        stock-chamber-camera)
            return 1
            ;;
        reporting-photos)
            migration_component_applicable "$component" && reporting_photos_action update
            ;;
        nozzle-camera|3do-camera)
            HOME="$pwd_home" K2_DEFER_FIRMWARE_RESTART=1 \
                sh "$INSTALLER_DIR/installer/extras/$1/install.sh"
            ;;
        nozzle-camera-mount-compatibility)
            HOME="$pwd_home" K2_DEFER_FIRMWARE_RESTART=1 \
                sh "$INSTALLER_DIR/installer/extras/nozzle-camera/uninstall.sh" --no-restart
            ;;
        nozzle-usb-cartographer)
            HOME="$pwd_home" K2_DEFER_FIRMWARE_RESTART=1 \
                sh "$INSTALLER_DIR/installer/extras/nozzle-usb-cartographer/install.sh" --refresh
            ;;
        fluidd)
            # Existing complete builds only need the printer-side bridge
            # refreshed. Older UIs must first obtain the combined release.
            if [ "$(cat /usr/share/fluidd/k2-device-cards-api.txt 2>/dev/null)" != 1 ] ||
               [ "$(cat /usr/share/fluidd/k2-settings-api.txt 2>/dev/null)" != 1 ] ||
               [ "$(cat /usr/share/fluidd/k2-ui-overlay-support.txt 2>/dev/null)" != 8 ] ||
               ! python3 "$INSTALLER_DIR/features/fluidd/download_build.py" --check-installed /usr/share/fluidd; then
                HOME="$pwd_home" sh "$INSTALLER_DIR/features/fluidd/install.sh" --nocam || return 1
            else
                HOME="$pwd_home" python3 "$INSTALLER_DIR/features/fluidd/configure_device.py" || return 1
            fi
            # Repair builds installed before the mktemp directory permission fix.
            chmod a+rx "$(readlink -f /usr/share/fluidd)" || return 1
            python3 "$INSTALLER_DIR/features/fluidd/set_release_source.py" \
                /usr/share/fluidd/release_info.json Rcpilot33 fluidd &&
            mkdir -p "$pwd_home/printer_data/config/updates" &&
            python3 "$INSTALLER_DIR/features/fluidd/reset_update_cache.py" restore \
                "$pwd_home/printer_data/config/updates/fluidd.cfg" &&
            HOME="$pwd_home" python3 "$INSTALLER_DIR/features/fluidd/configure_update_manager.py" &&
            HOME="$pwd_home" python3 \
                "$INSTALLER_DIR/scripts/moonraker_include.py" updates/fluidd.cfg || return 1
            if ! migration_is_complete fluidd-stale-update-cache-v2; then
                migration_reset_fluidd_update_cache \
                    "$pwd_home/printer_data/config/updates/fluidd.cfg"
            fi
            ;;
        better-init)
            shift
            HOME="$pwd_home" K2_DEFER_FIRMWARE_RESTART=1 \
                sh "$INSTALLER_DIR/features/better-init/install.sh" "$@"
            ;;
        start-print-fast-stop)
            HOME="$pwd_home" K2_DEFER_FIRMWARE_RESTART=1 \
                sh "$INSTALLER_DIR/features/macros/start_print/install_fast_stop.sh" --no-restart
            ;;
        *)
            warn "no repair action is registered for $component"
            return 1
            ;;
    esac
}

migration_component_restart_kind() {
    case "$1" in
        menu-command) echo none ;;
        stock-chamber-camera) echo none ;;
        reporting-photos) echo none ;;
        memory-management|cartographer-bridge|cartographer-preparation|cartographer-registration|prtouch-adaptive-mesh) echo code ;;
        cartographer|macros|save-config-restart|virtual-sdcard-guard|memory-diagnostics|abort_homing|screws_tilt_adjust|kamp-adaptive-purge|global-touch-offsets|global-prtouch-offsets|material-z-offsets|start-print-fast-stop|nozzle-camera|3do-camera|nozzle-usb-cartographer)
            echo code
            ;;
        moonraker-source|fluidd)
            echo moonraker
            ;;
        *)
            echo config
            ;;
    esac
}

migration_restart_moonraker() {
    restart_moonraker_and_wait
}

# Moonraker persists each web updater's remote version and download URL. A
# refresh against a fork with no releases leaves the previous repo's values in
# place. Start once without the Fluidd updater so Moonraker prunes that single
# saved entry, then restore its config for the normal final restart.
migration_reset_fluidd_update_cache() (
    local config helper
    config="$1"
    helper="$INSTALLER_DIR/features/fluidd/reset_update_cache.py"
    if ! python3 "$helper" disable "$config"; then
        python3 "$helper" restore "$config" || true
        return 1
    fi
    trap 'python3 "$helper" restore "$config" || warn "Fluidd updater config could not be restored"; migration_restart_moonraker || warn "Moonraker recovery restart failed"' 0
    trap 'exit 1' 1 2 15
    printf '\n--- Clearing stale Fluidd updater release state ---\n'
    migration_restart_moonraker || return 1
    python3 "$helper" check-absent || return 1
    python3 "$helper" restore "$config" || return 1
    trap - 0 1 2 15
)

migration_record_refreshed_component() {
    local component succeeded_file dependencies dependency
    component="$1"
    succeeded_file="$2"

    if ! grep -qxF "$component" "$succeeded_file" 2>/dev/null; then
        printf '%s\n' "$component" >> "$succeeded_file"
    fi

    # Cartographer's installer refreshes these shared Python dependencies.
    # Record them so a successful final restart does not offer them twice.
    case "$component" in
        cartographer) dependencies='save-config-restart virtual-sdcard-guard' ;;
        *) dependencies= ;;
    esac
    for dependency in $dependencies; do
        if migration_component_applicable "$dependency" 2>/dev/null && \
           ! grep -qxF "$dependency" "$succeeded_file" 2>/dev/null; then
            printf '%s\n' "$dependency" >> "$succeeded_file"
        fi
    done
}

# Fluidd can discover or rebuild macro metadata when the repaired Klipper
# configuration becomes active. Reapply the intended layout after the one
# shared protected restart, then read Moonraker's database back before marking
# the component current. This prevents a successful installer message when the
# controls actually remain uncategorized.
migration_reconcile_fluidd_layout() {
    local component pwd_home layout verifier
    component="$1"
    pwd_home=$(awk -F: '$1=="root"{print $6}' /etc/passwd)
    [ -n "$pwd_home" ] || pwd_home="$HOME"
    verifier="$INSTALLER_DIR/installer/migrations/verify_fluidd_layout.py"

    case "$component" in
        memory-management)
            "${K2_PYTHON:-python3}" -B "$INSTALLER_DIR/scripts/page_cache.py" --verify
            return
            ;;
        cartographer|cartographer-plate-workflow)
            layout="$INSTALLER_DIR/installer/extras/cartographer-macros/configure_fluidd_layout.py"
            if migration_component_installed cartographer-plate-workflow 2>/dev/null; then
                HOME="$pwd_home" python3 "$layout" --show-plate-selectors || return 1
            else
                HOME="$pwd_home" python3 "$layout" || return 1
            fi
            ;;
        macros)
            # Standard retains factory M141 and has no Bed Assist editor.
            [ "${K2_PRINTER_MODEL:-}" != F021 ] || return 0
            layout="$INSTALLER_DIR/features/macros/m191/configure_fluidd_layout.py"
            HOME="$pwd_home" python3 "$layout" || return 1
            ;;
        global-touch-offsets)
            layout="$INSTALLER_DIR/installer/extras/global-touch-offsets/configure_fluidd_layout.py"
            HOME="$pwd_home" python3 "$layout" || return 1
            ;;
        material-z-offsets|3do-camera|prtouch-adaptive-mesh)
            layout="$INSTALLER_DIR/installer/extras/$component/configure_fluidd_layout.py"
            HOME="$pwd_home" python3 "$layout" || return 1
            ;;
        fluidd)
            HOME="$pwd_home" python3 "$INSTALLER_DIR/features/fluidd/configure_device.py" --check --live || return 1
            python3 "$INSTALLER_DIR/features/fluidd/download_build.py" --check-installed /usr/share/fluidd || return 1
            HOME="$pwd_home" python3 "$INSTALLER_DIR/features/fluidd/configure_update_manager.py" --check || return 1
            [ "$(cat /usr/share/fluidd/k2-device-cards-api.txt 2>/dev/null)" = 1 ] || return 1
            [ "$(cat /usr/share/fluidd/k2-settings-api.txt 2>/dev/null)" = 1 ] || return 1
            [ "$(cat /usr/share/fluidd/k2-ui-overlay-support.txt 2>/dev/null)" = 8 ] || return 1
            python3 - /usr/share/fluidd/release_info.json <<'PY'
import json
import sys
with open(sys.argv[1], encoding="utf-8") as source:
    release = json.load(source)
if release.get("project_owner") != "Rcpilot33" or release.get("project_name") != "fluidd":
    raise SystemExit(1)
PY
            [ "$?" -eq 0 ] || return 1
            if ! migration_is_complete fluidd-stale-update-cache-v2; then
                python3 "$INSTALLER_DIR/features/fluidd/reset_update_cache.py" check-fresh || return 1
            fi
            # Fluidd source metadata has its own verifier; it is not a macro
            # layout component accepted by verify_fluidd_layout.py.
            return 0
            ;;
        *)
            return 0
            ;;
    esac

    HOME="$pwd_home" python3 "$verifier" "$component"
}

# A full setup installs Fluidd before its shared final restart. Finish the
# updater-cache migration here as well, so a fresh install does not immediately
# offer the same Fluidd repair action in the update menu.
migration_mark_fresh_setup_component_current() {
    local component pwd_home
    component="$1"
    if [ "$component" = fluidd ]; then
        pwd_home=$(awk -F: '$1=="root"{print $6}' /etc/passwd)
        [ -n "$pwd_home" ] || pwd_home="$HOME"
        migration_reset_fluidd_update_cache \
            "$pwd_home/printer_data/config/updates/fluidd.cfg" || return 1
        migration_restart_moonraker || return 1
        migration_reconcile_fluidd_layout fluidd || return 1
    fi
    migration_mark_component_current "$component"
}

migration_apply_components() {
    local components_file succeeded activated failures component restart_kind restart_script moonraker_restart_required component_restart_kind
    local position=0 total
    components_file="$1"
    migration_require_idle || return 1
    total=$(grep -c . "$components_file") || total=0
    succeeded="/tmp/k2-update-succeeded.$$"
    activated="/tmp/k2-update-activated.$$"
    : > "$succeeded"
    : > "$activated"
    failures=0
    restart_kind=none
    moonraker_restart_required=0

    # Read the plan on fd 3 so child installers retain the terminal on stdin.
    # KAMP uses that terminal to offer its settings and firmware-retraction
    # questions even though the final protected restart remains deferred.
    while IFS= read -r component <&3; do
        [ -n "$component" ] || continue
        position=$((position + 1))
        # Ignore even a stale plan generated by an earlier installer version.
        if [ "$component" = axis-twist-removal ]; then
            warn 'Skipping optional ATC removal; it is available only in Optional extras'
            continue
        fi
        if grep -qxF "$component" "$succeeded" 2>/dev/null; then
            info "$(migration_component_label "$component") was already refreshed as a dependency"
            continue
        fi
        printf '\n--- [%s/%s] Refreshing %s ---\n' "$position" "$total" "$(migration_component_label "$component")"
        set -- "$component"
        if [ "$component" = better-init ] && [ "${OTA_REVIEW_ACTIVE:-0}" = 1 ] &&
           grep -qxF moonraker-service "$components_file" && ! grep -qxF moonraker-service "$succeeded"; then
            set -- "$component" --defer-moonraker-service
        fi
        if migration_repair_component "$@"; then
            migration_record_refreshed_component "$component" "$succeeded"
            component_restart_kind=$(migration_component_restart_kind "$component")
            if [ "$component_restart_kind" = moonraker ]; then
                moonraker_restart_required=1
            fi
            case "$component_restart_kind:$restart_kind" in
                code:*) restart_kind=code ;;
                config:none|config:moonraker) restart_kind=config ;;
                moonraker:none) restart_kind=moonraker ;;
            esac
        else
            warn "$(migration_component_label "$component") refresh failed; it remains pending"
            failures=$((failures + 1))
            # A later installer may still need to create custom/main.cfg.
            # Leave restart markers and migration receipts alone on failure.
            if [ "${OTA_REVIEW_ACTIVE:-0}" = 1 ]; then
                rm -f "$succeeded" "$activated"
                warn 'OTA repair incomplete. Skipping the final restart. Retry the setup review after fixing the error.'
                return 1
            fi
        fi
    done 3< "$components_file"

    if [ ! -s "$succeeded" ]; then
        rm -f "$succeeded" "$activated"
        warn 'no component refresh completed'
        return 1
    fi

    if [ -f /tmp/k2-klippy-code-restart-required ]; then
        restart_kind=code
    fi

    if [ "${OTA_REVIEW_ACTIVE:-0}" = 1 ] && [ -f "$MIGRATION_STATE_DIR/settings-restart-pending" ] && [ "$restart_kind" != code ]; then
        restart_kind=config
    fi

    if [ "$moonraker_restart_required" -eq 1 ] && \
       [ "$restart_kind" != moonraker ]; then
        printf '\n--- Restarting Moonraker before the protected restart ---\n'
        if ! migration_restart_moonraker; then
            rm -f "$succeeded" "$activated"
            warn 'Moonraker restart failed; completed repairs remain pending for verification'
            return 1
        fi
    fi

    if [ "$restart_kind" = none ]; then
        info 'The selected update does not require a restart.'
    elif [ "$restart_kind" = moonraker ]; then
        printf '\n--- Restarting Moonraker ---\n'
        restart_script=
    else
        printf '\n--- Final protected restart ---\n'
    fi
    if [ "$restart_kind" = code ] || [ -f /tmp/k2-klippy-code-restart-required ]; then
        restart_script="$INSTALLER_DIR/scripts/klippy_code_restart.sh"
    elif [ "$restart_kind" != moonraker ]; then
        restart_script="$INSTALLER_DIR/scripts/firmware_restart.sh"
    fi

    if [ "$restart_kind" = none ] || \
       { [ "$restart_kind" = moonraker ] && migration_restart_moonraker; } || \
       { [ "$restart_kind" != moonraker ] && K2_DEFER_FIRMWARE_RESTART=0 sh "$restart_script"; }; then
        if [ "${OTA_REVIEW_ACTIVE:-0}" = 1 ]; then
            rm -f "$MIGRATION_STATE_DIR/settings-restart-pending" || return 1
        fi
        printf '\n--- Verifying installed component state ---\n'
        position=0
        total=$(grep -c . "$succeeded") || total=0
        while IFS= read -r component; do
            position=$((position + 1))
            printf '  [%s/%s] Checking %s\n' "$position" "$total" "$(migration_component_label "$component")"
            if migration_reconcile_fluidd_layout "$component"; then
                printf '%s\n' "$component" >> "$activated"
            else
                warn "$(migration_component_label "$component") post-restart verification failed; leaving its update pending"
                failures=$((failures + 1))
            fi
        done < "$succeeded"

        while IFS= read -r component; do
            if ! migration_mark_component_current "$component"; then
                failures=$((failures + 1))
            fi
        done < "$activated"
        rm -f "$succeeded" "$activated"
        if [ "$failures" -eq 0 ]; then
            printf '\n%s\n' "$(c_green 'Selected updates installed and activated successfully.')"
        else
            warn 'one or more updates remain pending; review the messages above'
        fi
    else
        rm -f "$succeeded" "$activated"
        warn 'final protected restart failed; completed repairs remain pending for verification'
        warn 'power-cycle before homing or attempting a print'
        return 1
    fi

    [ "$failures" -eq 0 ]
}

menu_update_results() {
    local pending_file n component all_choice details_choice choice one_file
    mkdir -p "$MIGRATION_STATE_DIR"
    : > "$MIGRATION_INITIALIZED"
    while :; do
        clear
        ui_heading 'INSTALLER UPDATE RESULTS'
        printf '\n'
        migration_print_state_summary
        pending_file="/tmp/k2-update-pending.$$"
        migration_pending_components > "$pending_file"
        if [ ! -s "$pending_file" ]; then
            rm -f "$pending_file"
            printf '%s\n\n' "$(c_green 'All installed components are current. No repair action is pending.')"
            press_enter
            return 0
        fi

        printf 'Recommended updates for components installed on this printer:\n\n'
        n=0
        while IFS= read -r component; do
            n=$((n + 1))
            ui_menu_item "$n" "$(migration_component_label "$component")" "$(c_yellow 'ACTION NEEDED')"
        done < "$pending_file"
        all_choice=$((n + 1))
        details_choice=$((n + 2))
        ui_menu_item "$all_choice" 'Apply all recommended updates'
        ui_menu_item "$details_choice" 'Explain why each update is needed'
        printf '\n  0. Finish later / Back\n\nSelect [0-%s]: ' "$details_choice"
        read_prompt choice
        case "$choice" in
            0|b|B|q|Q)
                rm -f "$pending_file"
                return 0
                ;;
            ''|*[!0-9]*) ;;
            *)
                if [ "$choice" -eq "$all_choice" ] 2>/dev/null; then
                    if confirm 'Refresh every listed component? Installers may restart Klipper as required.'; then
                        migration_apply_components "$pending_file" || true
                        press_enter
                    fi
                elif [ "$choice" -eq "$details_choice" ] 2>/dev/null; then
                    rm -f "$pending_file"
                    migration_print_details
                    continue
                elif [ "$choice" -ge 1 ] 2>/dev/null && [ "$choice" -le "$n" ] 2>/dev/null; then
                    component=$(sed -n "${choice}p" "$pending_file")
                    one_file="/tmp/k2-update-one.$$"
                    printf '%s\n' "$component" > "$one_file"
                    if confirm "Refresh $(migration_component_label "$component") now?"; then
                        migration_apply_components "$one_file" || true
                        press_enter
                    fi
                    rm -f "$one_file"
                fi
                ;;
        esac
        rm -f "$pending_file"
    done
}

migration_restore_tracked_checkout() {
    local changes timestamp backup temporary
    changes=$(git -C "$INSTALLER_DIR" status --porcelain --untracked-files=no 2>/dev/null)
    [ -n "$changes" ] || return 0

    warn 'tracked installer files have local modifications.'
    printf '\nChanged tracked files:\n%s\n\n' "$changes"
    printf 'The installer can save these edits as a patch, restore only tracked files\n'
    printf 'to the current commit, and then continue the update. Untracked files are kept.\n\n'
    if ! confirm 'Back up and discard these tracked installer edits?'; then
        warn 'update stopped without changing the local edits.'
        press_enter
        return 1
    fi

    mkdir -p "$MIGRATION_STATE_DIR"
    timestamp=$(date '+%Y%m%d-%H%M%S' 2>/dev/null || echo unknown-time)
    backup="$MIGRATION_STATE_DIR/local-changes-$timestamp-$$.patch"
    temporary="$backup.tmp"
    if ! git -C "$INSTALLER_DIR" diff --binary HEAD -- > "$temporary"; then
        rm -f "$temporary"
        warn 'could not back up the tracked installer edits; nothing was restored.'
        press_enter
        return 1
    fi
    if ! mv -f "$temporary" "$backup"; then
        rm -f "$temporary"
        warn 'could not preserve the tracked installer edit backup; nothing was restored.'
        press_enter
        return 1
    fi

    if ! git -C "$INSTALLER_DIR" reset --hard HEAD; then
        warn "restore failed; the saved patch is at $backup"
        press_enter
        return 1
    fi
    if [ -n "$(git -C "$INSTALLER_DIR" status --porcelain --untracked-files=no 2>/dev/null)" ]; then
        warn "tracked installer changes remain after restore; the saved patch is at $backup"
        press_enter
        return 1
    fi

    info "tracked installer files restored to the current commit"
    info "previous local edits saved at $backup"
}

migration_replace_diverged_checkout() {
    local branch remote refresh git_bin backup
    branch="$1"
    if [ "$branch" = detached ]; then
        warn 'the installer is on a detached commit and cannot select a replacement branch safely.'
        return 1
    fi

    remote=$(git -C "$INSTALLER_DIR" remote get-url origin 2>/dev/null || true)
    refresh="$INSTALLER_DIR/bootstrap/repository-refresh.sh"
    git_bin=$(command -v git 2>/dev/null || true)
    backup="$REPOSITORY_RECOVERY_ROOT/previous-checkout"
    if [ -z "$remote" ] || [ -z "$git_bin" ] || [ ! -f "$refresh" ]; then
        warn 'automatic repository recovery is unavailable; re-run bootstrap.sh.'
        return 1
    fi

    printf '\n%s\n' "$(c_yellow 'The installer branch cannot be updated with a normal fast-forward.')"
    printf 'Option 6 can replace it with a clean clone of branch: %s\n' "$branch"
    printf 'The complete current checkout, including Git history and local files,\n'
    printf 'will be retained at:\n  %s\n\n' "$backup"
    printf '%s\n\n' "$(c_yellow 'WARNING: Any previous repository recovery backup will be deleted after the new clone is ready.')"
    if ! confirm 'Replace the installer checkout and retain this one recovery backup?'; then
        warn 'repository replacement cancelled; the current checkout was not replaced.'
        return 1
    fi

    sh "$refresh" "$remote" "$branch" "$INSTALLER_DIR" \
        "$REPOSITORY_RECOVERY_ROOT" "$git_bin"
}

migration_pull_installer() {
    local review_after old new branch temporary
    review_after="$1"
    clear
    ui_heading 'UPDATE INSTALLER'
    printf '\n'
    migration_require_idle || return 1
    ensure_path
    if [ ! -d "$INSTALLER_DIR/.git" ]; then
        warn "$INSTALLER_DIR is not a git checkout - cannot auto-update."
        warn 'Re-run bootstrap.sh from the host to refresh.'
        press_enter
        return 1
    fi

    old=$(git -C "$INSTALLER_DIR" rev-parse --verify HEAD 2>/dev/null || echo unknown)
    branch=$(git -C "$INSTALLER_DIR" symbolic-ref --quiet --short HEAD 2>/dev/null || echo detached)
    migration_restore_tracked_checkout || return 1

    # Preserve the old code's view of installed optional components before a
    # pull can introduce stricter or renamed detectors.
    migration_capture_installed_components

    info "git pull in $INSTALLER_DIR"
    # Pull the branch shown by this menu explicitly. A checkout created with
    # `git checkout -B` may retain stale upstream metadata, causing a plain
    # `git pull` to succeed against a different branch without updating HEAD.
    if ! (cd "$INSTALLER_DIR" && git pull --ff-only origin "$branch"); then
        warn 'normal git pull failed.'
        if ! migration_replace_diverged_checkout "$branch"; then
            warn 'the current menu remains loaded.'
            press_enter
            return 1
        fi
    fi
    new=$(git -C "$INSTALLER_DIR" rev-parse --verify HEAD 2>/dev/null || echo unknown)
    mkdir -p "$MIGRATION_STATE_DIR"
    temporary="$MIGRATION_STATE_DIR/.last-pull.$$"
    printf '%s|%s|%s\n' "$old" "$new" "$branch" > "$temporary"
    migration_write_atomic "$MIGRATION_LAST_PULL" "$temporary"
    if [ "$review_after" = yes ]; then
        : > "$MIGRATION_STATE_DIR/review-after-reload"
    fi
    printf '\n%s\n' "$(c_green 'Update complete. Reloading the installer...')"
    exec sh "$INSTALLER_DIR/menu.sh"
}

menu_update_installer() {
    while :; do
        clear
        ui_heading 'UPDATE INSTALLER'
        printf '\n'
        local notice
        notice=$(ota_review_notice)
        if [ -n "$notice" ]; then
            ui_menu_item 1 'Review installed setup and firmware change' "$notice"
        else
            ui_menu_item 1 'Update and review required actions'
        fi
        ui_menu_item 2 'Review pending update actions'
        ui_menu_item 3 'Update installer files only'
        ui_menu_item 4 'Review and restore saved settings'
        ui_menu_item 5 'Save current setup before a firmware OTA'
        printf '\n  0. Back\n\nSelect [0-5]: '
        read_prompt choice
        case "$choice" in
            1|4)
                if [ "$choice" = 4 ] || [ -n "$notice" ]; then
                    menu_review_setup
                else
                    migration_pull_installer yes
                fi ;;
            2) menu_update_results ;;
            5) run_logged_install ota-backup ota_save_before_update; press_enter ;;
            3)
                printf '\nUpdating files without repairs can leave installed generated files behind.\n'
                printf 'Pending actions will remain available from this menu.\n\n'
                if confirm 'Update installer files only?'; then migration_pull_installer no; fi
                ;;
            0|b|B|q|Q) return ;;
            *) ;;
        esac
    done
}

menu_review_setup() {
    local status=0
    run_logged_install ota-review ota_review || status=$?
    bootstrap_needs_review=0
    ota_bootstrap_check || bootstrap_needs_review=1
    if bootstrap_home_ready; then export HOME=/mnt/UDISK/root; fi
    press_enter
    return "$status"
}

migration_offer_on_startup() {
    local old new branch temporary setup
    if [ -f "$MIGRATION_STATE_DIR/review-after-reload" ]; then
        rm -f "$MIGRATION_STATE_DIR/review-after-reload"
        [ "${bootstrap_needs_review:-0}" = 0 ] || return 0
        setup=$(sed -n 's/^setup=//p' "$OTA_SNAPSHOT" 2>/dev/null) || setup=
        if [ -z "$(ota_baseline_firmware)" ] || [ ! -f "$MIGRATION_STATE_DIR/settings-$setup.zip" ] || [ -n "$(ota_review_notice)" ]; then
            menu_review_setup || return 0
            # Back on the first review leaves the setup unverified.
            [ -n "$(ota_baseline_firmware)" ] && [ -z "$(ota_review_notice)" ] || return 0
        fi
        menu_update_results
        return
    fi
    [ "${bootstrap_needs_review:-0}" = 0 ] && [ -z "$(ota_review_notice)" ] || return 0
    # The pre-tracker updater could not write a handoff record before pulling
    # this code. A fast-forward pull normally leaves ORIG_HEAD available, so
    # recover it for the first report when possible. The catalog remains
    # authoritative if that Git metadata is unavailable.
    if [ ! -f "$MIGRATION_LAST_PULL" ] && [ -d "$INSTALLER_DIR/.git" ]; then
        old=$(git -C "$INSTALLER_DIR" rev-parse --verify ORIG_HEAD 2>/dev/null || true)
        new=$(git -C "$INSTALLER_DIR" rev-parse --verify HEAD 2>/dev/null || true)
        if [ -n "$old" ] && [ -n "$new" ] && [ "$old" != "$new" ]; then
            branch=$(git -C "$INSTALLER_DIR" symbolic-ref --quiet --short HEAD 2>/dev/null || echo detached)
            mkdir -p "$MIGRATION_STATE_DIR"
            temporary="$MIGRATION_STATE_DIR/.last-pull.$$"
            printf '%s|%s|%s\n' "$old" "$new" "$branch" > "$temporary"
            migration_write_atomic "$MIGRATION_LAST_PULL" "$temporary"
        fi
    fi
    # First tracker-aware launch on a legacy installation.  An unconfigured
    # printer has no applicable components and is left at the normal main menu.
    if [ ! -f "$MIGRATION_INITIALIZED" ] && migration_has_pending; then
        menu_update_results
    fi
}
