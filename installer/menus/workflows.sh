#!/bin/sh
# Workflow-oriented menu groups. The underlying installers remain in their
# original locations so existing symlinks and upstream paths stay stable.

menu_install_paths() {
    while :; do
        clear
        ui_heading 'INSTALL OR CHANGE SETUP'
        printf '\n Current setup: %s\n\n' "$(c_cyan "$(detect_install_profile)")"

        if has_cartographer_configuration; then
            if [ "${K2_PRINTER_MODEL:-}" = F008 ]; then
                ui_menu_item 1 'Return to stock PR Touch' "$(c_yellow 'EXPERIMENTAL - K2 PLUS')"
            fi
            ui_menu_item 2 'Repair or complete Cartographer setup' "$(state_available)"
        else
            local profile
            profile="$(detect_install_profile)"
            case "$profile" in
                'stock probe / no-Cartographer')
                    ui_menu_item 1 'Repair stock probe / no-Cartographer setup' "$(state_installed)"
                    if saved_cartographer_profile; then
                        ui_menu_item 2 'Restore saved Cartographer setup' "$(state_available)"
                    else
                        ui_menu_item 2 'Convert stock setup to Cartographer' "$(state_available)"
                    fi
                    ;;
                *)
                    ui_menu_item 1 'Install stock probe / no-Cartographer setup' "$(state_available)"
                    ui_menu_item 2 'Install Cartographer setup' "$(state_available)"
                    ;;
            esac
        fi

        printf '\n  0. Back\n\nSelect [0-2]: '
        read_prompt c
        case "$c" in
            1)
                if has_cartographer_configuration; then
                    run_logged_install return-to-stock menu_return_to_stock
                    probe_change_result
                else
                    run_logged_install stock-probe menu_install_no_carto
                fi
                ;;
            2)
                if ! has_cartographer_configuration && saved_cartographer_profile; then
                    run_logged_install restore-cartographer probe_conversion restore-carto
                    probe_change_result
                else
                    run_logged_install cartographer menu_install_all
                fi ;;
            0|b|B|q|Q) return ;;
            *) ;;
        esac
    done
}

saved_cartographer_profile() {
    [ "${K2_PRINTER_MODEL:-}" = F008 ] &&
        [ -f "$MIGRATION_STATE_DIR/../probe-profiles/cartographer.zip" ]
}

probe_change_result() {
    if [ -e "$MIGRATION_STATE_DIR/../stock-probe-pending" ]; then
        warn 'Probe change pending. Do not home or print. Reopen the installer to verify or roll back.'
        exit 0
    fi
    press_enter
}

probe_conversion() {
    local action="$1"
    shift
    python3 -IBS -u "$INSTALLER_DIR/installer/stock_probe.py" "$action" "$(detect_installed_firmware)" "$@"
}

menu_return_to_stock() {
    [ "${K2_PRINTER_MODEL:-}" = F008 ] || { warn 'Return to PR Touch requires a K2 Plus.'; return 1; }
    ui_heading 'RETURN TO STOCK PR TOUCH - EXPERIMENTAL'
    printf 'Stock or dual-slot custom kernel. Axes may stay homed during setup.\n'
    printf 'Keep the printer idle with 3DO video and all heaters off. The hotend must be below 50 C.\n'
    printf 'The bed and chamber may still be cooling during setup.\n'
    local missing
    missing=$(ota_scan cartographer "$(ota_setup_options cartographer)") || return 1
    if [ -n "$missing" ]; then warn "Finish setup review first: $missing"; return 1; fi
    probe_conversion prepare
}

menu_probe_recovery() {
    local phase setup answer rollback=1 source=cartographer
    ui_heading 'PROBE CHANGE PENDING - DO NOT HOME OR PRINT'
    phase=$(cat "$MIGRATION_STATE_DIR/../stock-probe-pending/phase") || return 1
    if [ -f "$MIGRATION_STATE_DIR/../stock-probe-pending/source" ]; then
        source=$(cat "$MIGRATION_STATE_DIR/../stock-probe-pending/source") || return 1
    fi
    case "$phase" in
        stock-probe|stock-probe\ *) setup=stock-probe
            printf 'Power off fully and disconnect Cartographer while off. Check stock PR Touch, then power on.\n' ;;
        cartographer\ *) setup=cartographer
            printf 'Power off fully and reconnect Cartographer while off, then power on.\n' ;;
        applying|restoring) setup=
            warn 'Interrupted file changes. Restore the backup before continuing.' ;;
        *) warn 'Unknown backup state. Inspect the installer log.'; return 1 ;;
    esac
    if [ -n "$setup" ]; then
        if [ "$setup" = "$source" ] || grep -Fxq "setup=$setup" "$OTA_SNAPSHOT" 2>/dev/null; then rollback=0; fi
        printf '1. Confirm full power cycle and verify %s\n' "$setup"
    fi
    [ "$rollback" = 0 ] || printf '2. Roll back to the %s backup\n' "$source"
    printf '0. Exit and leave pending\nSelect > '
    read_prompt answer
    case "$answer" in
        1) [ -n "$setup" ] || return 1
           printf 'Checking the new boot, probe and printer state...\n'
           probe_conversion verify "$setup" || return 1
           printf 'Verifying installed components, Fluidd and OTA settings...\n'
           PROBE_CONVERSION="$rollback" ota_setup_installed "$setup" || return 1
           printf 'Rechecking the running setup and archiving the backup...\n'
           probe_conversion finish "$setup" ;;
        2) [ "$rollback" = 1 ] || return 1
           probe_conversion rollback ;;
        *) return 0 ;;
    esac
}

menu_cartographer_tools() {
    while :; do
        clear
        local chw cfw usb offset normal_flash_state dfu_flash_state carto_version
        carto_version="$(_detect_carto_version_string || true)"
        chw="$(detect_carto_display_hw "$carto_version")"
        cfw="$(detect_carto_fw "$carto_version")"
        usb="$(detect_carto_usb_state)"
        offset="$(detect_carto_offset_label)"

        case "$usb" in
            *'runtime USB detected'*|*'Katapult bootloader detected'*)
                normal_flash_state=$(c_green 'READY')
                dfu_flash_state=$(state_recovery)
                ;;
            *'DFU recovery mode detected'*)
                normal_flash_state=$(c_yellow 'USE DFU RECOVERY')
                dfu_flash_state=$(c_green 'READY')
                ;;
            *)
                normal_flash_state=$(state_requires 'USB PROBE')
                dfu_flash_state=$(state_recovery)
                ;;
        esac

        ui_heading 'CARTOGRAPHER TOOLS'
        printf '\n Hardware : %s\n' "$(c_cyan "${chw:-unknown}")"
        printf ' Firmware : %s\n' "$(c_cyan "${cfw:-unknown}")"
        printf ' USB      : %s\n' "$(c_cyan "${usb:-unknown}")"
        printf ' Mount    : %s\n\n' "$(c_cyan "$offset")"

        ui_menu_item 1 'Normal USB / Katapult firmware flash' "$normal_flash_state"
        ui_menu_item 2 'DFU recovery flash' "$dfu_flash_state"
        if is_cartographer; then
            ui_menu_item 3 'Select mount and probe offsets' "$(c_green 'CONFIGURED')"
            ui_menu_item 4 'Calibration and setup checklist' "$(state_available)"
        else
            ui_menu_item 3 'Select mount and probe offsets' "$(state_requires 'CARTOGRAPHER')"
            ui_menu_item 4 'Calibration and setup checklist' "$(state_requires 'CARTOGRAPHER')"
        fi
        ui_menu_item 5 'Firmware and DFU notes' "$(state_available)"

        printf '\n  0. Back\n\nSelect [0-5]: '
        read_prompt c
        case "$c" in
            1) carto_fw_launch ;;
            2) carto_fw_dfu_launch ;;
            3) run_extra_name cartographer-offset-setup ;;
            4) show_cartographer_setup_checklist ;;
            5) menu_carto_fw_notes ;;
            0|b|B|q|Q) return ;;
            *) ;;
        esac
    done
}

menu_carto_fw_notes() {
    while :; do
        clear
        ui_heading 'CARTOGRAPHER FIRMWARE NOTES'
        printf '\n  1. Normal USB / Katapult flashing notes\n'
        printf '  2. DFU recovery notes\n'
        printf '  0. Back\n\nSelect [0-2]: '
        read_prompt c
        case "$c" in
            1) carto_fw_show_katapult_notes ;;
            2) carto_fw_show_dfu_notes ;;
            0|b|B|q|Q) return ;;
            *) ;;
        esac
    done
}

show_cartographer_setup_checklist() {
    clear
    ui_heading 'CARTOGRAPHER SETUP CHECKLIST'
    if ! is_cartographer; then
        printf '\n%s\n' "$(c_yellow 'Cartographer must be installed before calibration.')"
        press_enter
        return
    fi

    cat <<'EOF'

  1. Confirm the correct physical mount and offset preset is selected.
  2. Confirm the installer restart or stock SAVE_CONFIG host restart completed.
     If it reported an error, power-cycle the printer before the next G28.
     With the plate installed and clearance for travel, check CARTOGRAPHER_QUERY
     and home XY (G28 X Y). Calibrate the first Scan model before homing Z.
     On a K2 Pro with the Stranula mount, verify the loaded reference is 150,150,
     mesh bounds are 10,5 to 290,280 and Y endstop/minimum are both -0.7.
     On K2 Standard with 5.8 mm Stranula spacers verify reference 130,130,
     mesh 10,5 to 250,240 and Y endstop/minimum 2.8. Keep nozzle Y >= 2.8.
     Z_TILT_ADJUST applies only to the dual-Z Plus.
EOF
    if is_carto_plate_workflow; then
        cat <<'EOF'
  3. Cartographer plate profiles and automatic selection are installed. With
     the correct plate on the bed, first press exactly one selector in Fluidd:

       DEFAULT - Default / fallback
       Creality Print selectors (when enabled):
         Textured PEI (Creality Print)
         Epoxy Resin (Creality Print)
         High Temp (Creality Print)
         Customized (Creality Print)
       Orca selectors (when enabled):
         Smooth Cool Plate (Orca)
         Engineering Plate (Orca)
         Smooth High Temp Plate (Orca)
         Textured PEI Plate (Orca)
         Textured Cool Plate (Orca)
         Cool Plate (SuperTack) (Orca)

     Then press the required shared action:

       CARTO_SCAN_CALIBRATE  - Calibrate selected Scan model
       CARTO_TOUCH_CALIBRATE - Calibrate selected Touch model
       CARTO_LOAD            - Load selected Scan + Touch models

     Selection alone does not load a model. After calibration, run:

       BED_MESH_CALIBRATE

  4. The plate selected in your slicer automatically loads the matching
     calibrated Cartographer models.
EOF
    else
        if is_surface_wrap; then
            cat <<'EOF'
  3. The optional Cartographer plate workflow is INCOMPLETE. Open Extras and
     run "Cartographer plate workflow" to install its missing
     component before relying on automatic plate selection.
EOF
        else
            cat <<'EOF'
  3. In Fluidd's "Cartographer Calibration" group, press DEFAULT to select
     the default profile. Then use the required button:

       CARTO_SCAN_CALIBRATE  - Calibrate the selected Scan model
       CARTO_TOUCH_CALIBRATE - Calibrate the selected Touch model
       CARTO_LOAD            - Load existing selected Scan + Touch models

     Selection alone does not load a model.
     Optional named plate selectors and automatic slicer selection are not
     installed. Enable "Cartographer plate workflow" from Extras to reveal
     those selectors and install the slicer wrapper.
EOF
        fi
        cat <<'EOF'
  4. Until then, follow the standard Cartographer calibration workflow for the
     active default plate: DEFAULT, CARTO_SCAN_CALIBRATE, and
     CARTO_TOUCH_CALIBRATE. Use CARTO_LOAD for existing calibrated models.
     Slicer plate selection will not switch models.
EOF
    fi
    cat <<'EOF'
  5. Test homing and probing before starting a print.

EOF
    press_enter
}

run_protected_firmware_restart() {
    clear
    ui_heading 'APPLY MACRO OR PRINTER-SETTING UPDATES'
    cat <<'EOF'

This reloads Klipper configuration and macros, resets the connected MCUs, and
waits for the K2 motor-controller initialization interval to finish.

Use this after updating an already-installed symlinked .cfg file or making a
configuration-only change. It does not reload imported Klippy Python modules.

The restart stops an active print. Confirm the printer is idle before
continuing.

EOF
    if ! confirm 'Run the protected firmware restart now?'; then
        printf '\nCancelled; no restart was requested.\n'
        press_enter
        return
    fi

    migration_require_idle || { press_enter; return 1; }
    printf '\n'
    if sh "$INSTALLER_DIR/scripts/firmware_restart.sh"; then
        printf '\n%s\n' "$(c_green 'Protected firmware restart completed successfully.')"
    else
        printf '\n%s\n' "$(c_red 'Protected firmware restart failed.')"
        printf 'Check Fluidd and fully power-cycle before the next G28.\n'
    fi
    press_enter
}

run_protected_klippy_code_restart() {
    clear
    ui_heading 'APPLY KLIPPER FEATURE-CODE UPDATES'
    cat <<'EOF'

This starts a fresh Klippy host process to reload already-installed Python
modules, then performs firmware-reset recovery and waits for the complete K2
motor-controller initialization interval.

Use this after updating Python source whose installer symlink is already in
place. If an update added a new module, include, generated file, or changed
installation wiring, reinstall that component instead.

The reload stops an active print. Confirm the printer is idle before
continuing. Never home between the host reload and firmware-reset stages.

EOF
    if ! confirm 'Run the protected Klippy code reload now?'; then
        printf '\nCancelled; no restart was requested.\n'
        press_enter
        return
    fi

    migration_require_idle || { press_enter; return 1; }
    printf '\n'
    if sh "$INSTALLER_DIR/scripts/klippy_code_restart.sh"; then
        printf '\n%s\n' "$(c_green 'Klippy Python modules and K2 MCU state reloaded successfully.')"
    else
        printf '\n%s\n' "$(c_red 'Protected Klippy code reload failed.')"
        printf 'Check Fluidd and fully power-cycle before the next G28.\n'
    fi
    press_enter
}

menu_page_cache() {
    local flag mode choice
    flag="$MIGRATION_STATE_DIR/clear-page-cache-after-restart"
    while :; do
        clear
        ui_heading 'PAGE CACHE MAINTENANCE'
        mode=OFF
        if [ -d "$flag" ]; then mode=ON; fi
        printf '\n  Clear after successful protected restarts   %s\n\n' "$mode"
        cat <<'EOF'
  Option 1 is experimental. It syncs writes and frees clean file cache once.
  Expect a brief CPU and disk load while the cache refills. It does not
  compact memory. Use only when idle with all heater targets at zero.

  Automatic mode includes protected SAVE_CONFIG and installer restarts.
  A busy printer or an unavailable status check skips the clear.

EOF
        ui_menu_item 1 'Clear page cache once now'
        if [ "$mode" = ON ]; then
            ui_menu_item 2 'Disable automatic clear'
        else
            ui_menu_item 2 'Enable automatic clear'
        fi
        ui_menu_item 3 'View memory, fragmentation and allocation stalls'
        printf '\n  0. Back\n\nSelect [0-3]: '
        read_prompt choice
        case "$choice" in
            1)
                if confirm 'Clear clean page cache once now?'; then
                    python3 -B "$INSTALLER_DIR/scripts/page_cache.py" --clear-once ||
                        warn 'Page-cache clear skipped or unverified.'
                    press_enter
                fi
                ;;
            2)
                if [ "$mode" = ON ]; then
                    rmdir "$flag" || { warn 'Could not disable automatic clear.'; press_enter; }
                elif confirm 'Clear page cache after each successful protected restart when idle?'; then
                    mkdir -p "$flag" || { warn 'Could not enable automatic clear.'; press_enter; }
                fi
                ;;
            3)
                "${K2_PYTHON:-python3}" -B "$INSTALLER_DIR/scripts/page_cache.py" --stats ||
                    warn 'Could not read memory statistics.'
                press_enter
                ;;
            0|b|B|q|Q) return ;;
        esac
    done
}

memory_restart_ready() {
    is_memory_management && "${K2_PYTHON:-python3}" -B "$INSTALLER_DIR/scripts/page_cache.py" --verify
}

memory_restart_install() {
    migration_require_idle || return 1
    memory_management_configure install || return 1
    K2_DEFER_FIRMWARE_RESTART=0 sh "$INSTALLER_DIR/scripts/klippy_code_restart.sh" || return 1
    memory_restart_ready && migration_mark_component_current memory-management
}

menu_memory_management() {
    local flag helper choice mode
    flag="$MIGRATION_STATE_DIR/clear-page-cache-after-restart"
    helper="$INSTALLER_DIR/scripts/page_cache.py"
    while :; do
        clear
        ui_heading 'MEMORY MANAGEMENT'
        mode=OFF
        if [ -d "$flag" ]; then
            mode=ON
            if ! memory_restart_ready >/dev/null 2>&1; then
                mode='ON (apply installer updates to verify the restart hook)'
            fi
        fi
        printf '\n  Clear after restarts    %s\n\n' "$mode"
        printf '  Covers protected installer restarts, protected SAVE_CONFIG and\n'
        printf '  FIRMWARE_RESTART. Clears once when idle with heater targets at zero.\n\n'
        ui_menu_item 1 'View memory, fragmentation and allocation stalls'
        ui_menu_item 2 'Clear page cache once now'
        if [ "$mode" = OFF ]; then
            ui_menu_item 3 'Enable clearing after restarts'
        else
            ui_menu_item 3 'Disable clearing after restarts'
        fi
        ui_menu_item 4 'View maintenance history this boot'
        printf '\n  0. Back\n\nSelect [0-4]: '
        read_prompt choice
        case "$choice" in
            1) "${K2_PYTHON:-python3}" -B "$helper" --stats ;;
            2)
                confirm 'Clear clean page cache once when idle?' || continue
                "${K2_PYTHON:-python3}" -B "$helper" --clear-once ||
                    warn 'Page-cache clear skipped or unverified.'
                ;;
            3)
                if [ -d "$flag" ]; then
                    rmdir "$flag" || warn 'Could not disable clearing.'
                else
                    if ! memory_restart_ready >/dev/null 2>&1; then
                        confirm 'Enable clearing and install the hook with a protected Klipper restart?' || continue
                        memory_restart_install || {
                            warn 'Restart hook incomplete. Review installer updates before printing.'
                            press_enter
                            continue
                        }
                    else
                        confirm 'Enable one cache clear after successful restarts?' || continue
                    fi
                    mkdir -p "$flag" || warn 'Could not enable clearing.'
                fi
                ;;
            4) "${K2_PYTHON:-python3}" -B "$helper" --history ;;
            0|b|B|q|Q) return 0 ;;
            *) continue ;;
        esac
        press_enter
    done
}

menu_maintenance() {
    local reset_option cache_option cache_label last_option kernel_option
    while :; do
        clear
        ui_heading 'MAINTENANCE AND RECOVERY'
        printf '\n'
        ui_menu_item 1 'Core component installer' "$(c_cyan 'OPEN MENU')"
        ui_menu_item 2 'Apply macro or printer-setting updates'
        ui_menu_item 3 'Apply Klipper feature-code updates'
        pending_updates=$(migration_pending_component_count)
        if [ "$pending_updates" -gt 0 ]; then
            update_state=$(c_yellow "$pending_updates ACTION(S) PENDING")
        else
            update_state=$(c_green 'CURRENT')
        fi
        ui_menu_item 4 'Review installer update actions' "$update_state"
        if is_cartographer; then
            ui_menu_item 5 'PR Touch SAVE_CONFIG cleanup' "$(if is_prtouch_clean; then state_complete; else state_available; fi)"
            reset_option=6
        else
            reset_option=5
        fi
        ui_menu_item "$reset_option" 'Factory reset and cleanup tools' "$(state_destructive)"
        last_option=$reset_option
        cache_option=disabled
        if [ "${K2_PRINTER_MODEL:-}" = F008 ] || [ "${K2_PRINTER_MODEL:-}" = F012 ]; then
            cache_option=$((reset_option + 1))
            cache_label='Page cache maintenance'
            if command -v memory_management_supported >/dev/null 2>&1 && memory_management_supported; then
                cache_label='Memory management'
            fi
            ui_menu_item "$cache_option" "$cache_label"
            last_option=$cache_option
        fi
        kernel_option=disabled
        if [ "${K2_PRINTER_MODEL:-}" = F008 ]; then
            kernel_option=$((cache_option + 1))
            last_option=$kernel_option
            ui_menu_item "$kernel_option" 'Kernel and firmware' "$(c_yellow 'EXPERIMENTAL')"
        fi
        printf '\n  0. Back\n\nSelect [0-%s]: ' "$last_option"
        read_prompt c
        case "$c" in
            1) menu_features ;;
            2) run_protected_firmware_restart ;;
            3) run_protected_klippy_code_restart ;;
            4) menu_update_results ;;
            "$cache_option")
                [ "$cache_option" != disabled ] || continue
                if [ "$cache_label" = 'Memory management' ]; then
                    menu_memory_management
                else
                    menu_page_cache
                fi
                ;;
            "$reset_option") menu_factory_reset ;;
            "$kernel_option") [ "${K2_PRINTER_MODEL:-}" = F008 ] && menu_kernel ;;
            5) run_extra_name prtouch-cleanup ;;
            0|b|B|q|Q) return ;;
            *) ;;
        esac
    done
}
