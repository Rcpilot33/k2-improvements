#!/bin/sh
# Workflow-oriented menu groups. The underlying installers remain in their
# original locations so existing symlinks and upstream paths stay stable.

menu_install_paths() {
    while :; do
        clear
        ui_heading 'INSTALL OR CHANGE SETUP'
        printf '\n Current setup: %s\n\n' "$(c_cyan "$(detect_install_profile)")"

        if has_cartographer_configuration; then
            ui_menu_item 1 'Return to stock PR Touch' "$(c_yellow 'RECOVERY - PLANNED')"
            ui_menu_item 2 'Repair or complete Cartographer setup' "$(state_available)"
        else
            local profile
            profile="$(detect_install_profile)"
            case "$profile" in
                'stock probe / no-Cartographer')
                    ui_menu_item 1 'Repair stock probe / no-Cartographer setup' "$(state_installed)"
                    ui_menu_item 2 'Convert stock setup to Cartographer' "$(state_available)"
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
                    show_return_to_stock_planned
                else
                    run_logged_install stock-probe menu_install_no_carto
                fi
                ;;
            2) run_logged_install cartographer menu_install_all ;;
            0|b|B|q|Q) return ;;
            *) ;;
        esac
    done
}

show_return_to_stock_planned() {
    clear
    ui_heading 'RETURN TO STOCK PR TOUCH'
    printf '\n%s\n\n' "$(c_yellow 'RECOVERY WORKFLOW - NOT YET IMPLEMENTED')"
    printf 'The existing no-Cartographer installer does not safely remove an active\n'
    printf 'Cartographer setup. A future recovery workflow will restore PR Touch,\n'
    printf 'remove Cartographer overrides and services, repair the stock setup, and\n'
    printf 'require a full power cycle before homing.\n\n'
    printf 'Until that workflow is implemented and tested, use a known-good backup\n'
    printf 'or a factory reset instead of attempting a partial conversion here.\n'
    press_enter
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
  This experimental action syncs writes and frees clean file cache once.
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
        printf '\n  0. Back\n\nSelect [0-2]: '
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
            0|b|B|q|Q) return ;;
        esac
    done
}

memory_management_change() {
    local action
    action="$1"
    migration_require_idle || return 1
    memory_management_configure "$action" || return 1
    K2_DEFER_FIRMWARE_RESTART=0 sh "$INSTALLER_DIR/scripts/klippy_code_restart.sh" || return 1
    if [ "$action" = install ]; then
        "${K2_PYTHON:-python3}" -B "$INSTALLER_DIR/scripts/page_cache.py" --verify &&
            migration_mark_component_current memory-management || return 1
        info 'Memory management active. The monitor and log batching start with Klipper.'
    else
        info 'Memory management removed. Protected restart preference preserved.'
    fi
}

memory_toggle_clear() {
    if [ -d "$1" ]; then
        rmdir "$1" || warn 'Could not remove the setting.'
    else
        mkdir -p "$1" || warn 'Could not save the setting.'
    fi
}

menu_memory_management() {
    local choice selected package timer restart disabled flag helper printing print_flag
    disabled="$MIGRATION_STATE_DIR/memory-management/disabled"
    print_flag="$MIGRATION_STATE_DIR/memory-management/print-enabled"
    flag="$MIGRATION_STATE_DIR/clear-page-cache-after-restart"
    helper="$INSTALLER_DIR/scripts/page_cache.py"
    while :; do
        selected=no
        package='Not installed'
        timer=OFF
        restart=OFF
        printing=OFF
        [ ! -d "$flag" ] || restart=ON
        if memory_management_selected; then
            selected=yes
            package='Check installation'
            if is_memory_management && "${K2_PYTHON:-python3}" -B "$helper" --verify >/dev/null 2>&1; then
                package='Active'
            fi
            [ -d "$disabled" ] || timer=ON
            [ ! -d "$print_flag" ] || printing=ON
        fi
        clear
        ui_heading 'MEMORY MANAGEMENT'
        printf '\n  %-43s %s\n' 'Log batching and motion monitor' "$package"
        printf '  %-43s %s\n' 'Automatic idle clear (15 minutes)' "$timer"
        printf '  %-43s %s\n' 'Clear during printing (15 minutes)' "$printing"
        printf '  %-43s %s\n\n' 'Clear after firmware restart (option 5)' "$restart"
        cat <<'EOF'
  Experimental. Installation starts log batching and enables scheduled
  clearing unless previously disabled. Both start with Klipper.
  Clearing can briefly increase CPU and disk activity.
EOF
        if [ "$selected" = yes ]; then
            printf '  With the updated worker, option 5 covers standard and protected resets.\n'
            printf '  Idle clears allow manual heating after 10 quiet seconds.\n'
            printf '  Only option 8 allows clears during steady printing.\n  Pauses and uncertain status defer clearing.\n\n'
        else
            printf '  Without the add-on, option 5 covers protected restarts only.\n'
            printf '  Clearing requires zero heater targets.\n\n'
        fi
        ui_menu_item 1 'Install or update memory management'
        ui_menu_item 2 'View memory, fragmentation and allocation stalls'
        ui_menu_item 3 'Clear page cache once now'
        if [ "$timer" = ON ]; then
            ui_menu_item 4 'Disable automatic idle clearing'
        else
            ui_menu_item 4 'Enable automatic idle clearing'
        fi
        if [ "$restart" = ON ]; then
            ui_menu_item 5 'Disable clearing after firmware restarts'
        else
            ui_menu_item 5 'Enable clearing after firmware restarts'
        fi
        ui_menu_item 6 'View maintenance history this boot'
        ui_menu_item 7 'Uninstall memory management'
        if [ "$printing" = ON ]; then
            ui_menu_item 8 'Disable clearing during prints'
        else
            ui_menu_item 8 'Enable clearing during prints (experimental)'
        fi
        printf '\n  0. Back\n\nSelect [0-8]: '
        read_prompt choice
        case "$choice" in
            1|7)
                if [ "$choice" = 1 ]; then
                    if confirm 'Install or refresh and perform a protected Klipper restart?'; then
                        memory_management_change install || warn 'Install or verification incomplete. Review before printing.'
                    fi
                elif [ "$selected" != yes ]; then
                    info 'Memory management is not installed.'
                elif confirm 'Remove log batching and both timers and perform a protected Klipper restart?'; then
                    memory_management_change remove || warn 'Removal or restart incomplete. Review before printing.'
                fi
                ;;
            2) "${K2_PYTHON:-python3}" -B "$helper" --stats ;;
            3)
                if confirm 'Clear clean page cache once when idle?'; then
                    "${K2_PYTHON:-python3}" -B "$helper" --clear-once ||
                        warn 'Page-cache clear skipped or unverified.'
                fi
                ;;
            4)
                if [ "$selected" != yes ]; then
                    info 'Install memory management first.'
                elif confirm 'Change automatic idle clearing?'; then
                    memory_toggle_clear "$disabled"
                fi
                ;;
            5) if confirm 'Change clearing after firmware restarts?'; then memory_toggle_clear "$flag"; fi ;;
            6) "${K2_PYTHON:-python3}" -B "$helper" --history ;;
            8)
                if [ "$printing" = ON ]; then
                    rmdir "$print_flag" || warn 'Could not disable clearing during prints.'
                elif [ "$package" != Active ]; then
                    info 'Install or update memory management and verify it is active first.'
                else
                    warn 'Experimental. Cache clearing can cause a timing stall and spoil a print.'
                    if confirm 'Allow a guarded clear every 15 minutes during printing, including future prints?'; then
                        mkdir "$print_flag" || warn 'Could not enable clearing during prints.'
                    fi
                fi
                ;;
            0|b|B|q|Q) return ;;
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
        cache_option=$((reset_option + 1))
        ui_menu_item "$reset_option" 'Factory reset and cleanup tools' "$(state_destructive)"
        cache_label='Page cache maintenance'
        if command -v memory_management_supported >/dev/null 2>&1 && memory_management_supported; then
            cache_label='Memory management'
        fi
        ui_menu_item "$cache_option" "$cache_label"
        last_option=$cache_option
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
