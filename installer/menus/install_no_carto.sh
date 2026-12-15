#!/bin/sh
# Safe, resumable replacement for upstream no-carto.sh.
# Installs the same stock-probe feature set without Cartographer.

_INSTALL_NO_CARTO_ORDER='entware|is_entware|features/entware/install.sh
better-root|is_better_root|bootstrap/better-root/install.sh
better-init|is_better_init|features/better-init/install.sh
skip-setup|is_skip_setup|features/skip-setup/install.sh
moonraker|is_moonraker|features/moonraker/install.sh
fluidd|is_fluidd|features/fluidd/install.sh
screws_tilt_adjust|is_screws_tilt_firmware_restart|features/screws_tilt_adjust/install.sh
abort_homing|is_abort_homing_firmware_restart|features/abort_homing/install.sh
save-config-restart|is_save_config_restart|features/save-config-restart/install.sh
virtual-sdcard-guard|is_virtual_sdcard_guard|features/virtual-sdcard-guard/install.sh
macros|is_macros|features/macros/install.sh'

menu_install_no_carto() {
    clear
    ui_heading 'INSTALL STOCK PROBE / NO-CARTOGRAPHER SETUP'
    printf '\n'
    printf 'Safe, resumable replacement for Jacob10383%s no-carto.sh.\n' "'"
    printf 'Installs the same stock PR Touch feature set while skipping components\n'
    printf 'that are already installed. It does NOT install or remove Cartographer.\n\n'

    if has_cartographer_configuration; then
        printf '%s\n\n' "$(c_yellow 'An existing Cartographer configuration was found.')"
        printf 'This installer does not remove Cartographer or restore PR Touch config.\n'
        printf 'Use the appropriate cleanup/conversion procedure before selecting the\n'
        printf 'stock-probe setup on a converted printer.\n\n'
        press_enter
        return 1
    fi

    printf 'Plan:\n'
    local OLDIFS="$IFS"
    IFS='
'
    local n=0
    for line in $_INSTALL_NO_CARTO_ORDER; do
        n=$((n+1))
        local name=$(printf '%s' "$line" | cut -d'|' -f1)
        local det=$(printf '%s' "$line" | cut -d'|' -f2)
        local state
        if "$det" 2>/dev/null; then state=$(state_installed); else state=$(state_pending); fi
        printf '  %2d. %-34s %s\n' "$n" "$name" "$state"
    done
    IFS="$OLDIFS"

    printf '\n%s\n' "$(c_yellow 'WARNING: this can take 5-15 minutes and will modify Klipper.')"
    printf '         Make sure no print is active.\n\n'
    if ! confirm "Proceed with stock probe / no-Cartographer setup?"; then return 0; fi
    migration_require_idle || return 1
    if [ "${bootstrap_needs_review:-0}" = 1 ]; then
        ota_repair_bootstrap || return 1
    fi

    local installed=0 skipped=0 failed=0
    local migration_installed_file="/tmp/k2-setup-installed.$$"
    : > "$migration_installed_file"
    OLDIFS="$IFS"
    IFS='
'
    for line in $_INSTALL_NO_CARTO_ORDER; do
        local name=$(printf '%s' "$line" | cut -d'|' -f1)
        local det=$(printf '%s' "$line" | cut -d'|' -f2)
        local script_rel=$(printf '%s' "$line" | cut -d'|' -f3)
        local script="$INSTALLER_DIR/$script_rel"

        printf '\n--- %s ---\n' "$name"
        if "$det" 2>/dev/null; then
            info "already installed - skipping"
            skipped=$((skipped+1))
            continue
        fi
        if [ ! -f "$script" ]; then
            warn "missing $script - skipping"
            failed=$((failed+1))
            continue
        fi

        local pwd_home=$(awk -F: '$1=="root"{print $6}' /etc/passwd)
        [ -n "$pwd_home" ] || pwd_home=/mnt/UDISK/root
        info "running $name (HOME=$pwd_home)"
        # A full setup reloads Klipper once after all components are installed.
        # Individual component installers retain their immediate restart.
        if HOME="$pwd_home" K2_SKIP_BETTER_ROOT_LOGOUT=1 K2_DEFER_FIRMWARE_RESTART=1 sh "$script"; then
            installed=$((installed+1))
            case "$name" in
                moonraker|better-init|fluidd|screws_tilt_adjust|abort_homing|save-config-restart|virtual-sdcard-guard|macros)
                    printf '%s\n' "$name" >> "$migration_installed_file"
                    ;;
            esac
        else
            warn "$name install.sh failed (continuing)"
            failed=$((failed+1))
        fi
    done
    IFS="$OLDIFS"

    # Match the Cartographer essentials flow's Entware boot-hook safety net.
    if [ -f "$INSTALLER_DIR/features/entware/unslung.init" ] && \
       [ ! -f /etc/init.d/unslung ]; then
        cp "$INSTALLER_DIR/features/entware/unslung.init" /etc/init.d/unslung
        chmod +x /etc/init.d/unslung
        ln -sf /etc/init.d/unslung /etc/rc.d/S99unslung
        ln -sf /etc/init.d/unslung /etc/rc.d/K01unslung
        info "Entware unslung boot hook installed (S99unslung)"
    fi

    printf '\n--- final protected restart ---\n'
    if [ -f /tmp/k2-klippy-code-restart-required ]; then
        final_restart="$INSTALLER_DIR/scripts/klippy_code_restart.sh"
    else
        final_restart="$INSTALLER_DIR/scripts/firmware_restart.sh"
    fi
    if ! K2_DEFER_FIRMWARE_RESTART=0 sh "$final_restart"; then
        warn "final protected restart failed"
        failed=$((failed+1))
    elif command -v migration_mark_fresh_setup_component_current >/dev/null 2>&1; then
        while IFS= read -r name; do
            migration_mark_fresh_setup_component_current "$name" || \
                warn "$(migration_component_label "$name") update verification is incomplete; leaving its action pending"
        done < "$migration_installed_file"
    fi
    rm -f "$migration_installed_file"
    if [ "$failed" -eq 0 ]; then ota_setup_installed stock-probe || failed=$((failed+1)); fi

    printf '\n%s\n' '----------------------------------------------------------------'
    printf 'Stock-probe summary: %s installed, %s skipped, %s failed\n' \
        "$(c_green "$installed")" "$skipped" "$(c_red "$failed")"
    printf '%s\n\n' '----------------------------------------------------------------'
    printf 'Detected setup: %s\n\n' "$(detect_install_profile)"
    if [ "$failed" -eq 0 ]; then
        printf '%s\n' "$(c_green 'All requested components completed without a restart error.')"
        printf 'Continue with manual calibration.\n\n'
    else
        printf '%s\n' "$(c_red 'One or more components failed or reported a restart error.')"
        printf 'Review the output and power-cycle the printer before running G28.\n\n'
    fi
    press_enter
    [ "$failed" -eq 0 ]
}
