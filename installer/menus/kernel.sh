#!/bin/sh
# No kernel setup runs on installer startup, install or update.
kernel_action() (
    local log result=0
    [ "${K2_PRINTER_MODEL:-}" = F008 ] || return 1
    # Keep automatic menu redraws out of the history. Never pipe a kernel
    # write through tee or mix log headings with the check result on stdout.
    if [ "$1" = summary ]; then
        kernel_invoke "$1"
        return
    fi
    if log=$(installer_log_path) && installer_log_header "kernel-$1" >> "$log"; then
        export K2_KERNEL_LOG="$log"
    else
        warn 'Kernel logging unavailable. Continuing without a transcript.'
        log=
    fi
    kernel_invoke "$1" || result=$?
    if [ -n "$log" ]; then
        printf 'Kernel %s finished at %s (exit code %s).\n' "$1" "$(date)" "$result" >> "$log" ||
            warn 'Could not finish the kernel transcript.'
    fi
    return "$result"
)

kernel_invoke() {
    local probe_mode
    probe_mode=cartographer
    case "$1" in
        summary)
            if ! is_cartographer; then probe_mode=stock; fi ;;
        install|switch|trial|trial-available|A|B|verify|prepare-check|prepare)
            if ! is_cartographer; then
                if [ "$1" = install ] || has_cartographer_configuration; then
                    warn 'This action requires a complete Cartographer setup.'
                    if [ -n "${K2_KERNEL_LOG:-}" ]; then
                        echo 'Stopped. This action requires a complete Cartographer setup.' >> "$K2_KERNEL_LOG" || :
                    fi
                    return 1
                fi
                probe_mode=stock
            fi ;;
    esac
    "${K2_PYTHON:-python3}" -IBS -u "$INSTALLER_DIR/installer/kernel_slots.py" "$1" "$(detect_installed_firmware)" "$probe_mode"
}

kernel_check_revision() {
    printf '%s:%s:%s\n' "$(detect_installer_branch)" "$(detect_installer_commit)" "$(detect_installed_firmware)"
}

kernel_header() {
    # EX_TEMPFAIL (75) already printed a retry message. No boot data was read.
    kernel_action "$1" || [ "$?" -eq 75 ] || warn 'Cannot determine boot state. Leave firmware and boot settings alone.'
}

kernel_prepare_firmware() {
    printf '\n  Save your K2 Improvements settings and prepare the running slot.\n'
    printf '  Choose Creality firmware on the printer or via USB after preparation.\n'
    if kernel_action prepare-check && run_logged_install ota-backup ota_save_before_update; then
        kernel_action prepare
    else
        warn 'Preparation stopped. No boot settings changed.'
        return 1
    fi
}

menu_kernel_diagnostics() {
    local choice
    while :; do
        clear
        ui_heading 'ADVANCED KERNEL DIAGNOSTICS'
        printf '\n'
        kernel_header status
        printf '\n  Manual selection offers a Linux reboot or a power cycle.\n\n'
        ui_menu_item 1 'Verify both slots and the probe'
        ui_menu_item 2 'Select slot A for the next boot'
        ui_menu_item 3 'Select slot B for the next boot'
        ui_menu_item 4 'Check firmware update destination'
        ui_menu_item 5 'Save current setup before a firmware change'
        ui_menu_item 6 'Review setup and restore saved settings'
        ui_menu_item 7 'Measure stock chamber camera performance'
        printf '\n  0. Back\n\nSelect [0-7]: '
        read_prompt choice
        case "$choice" in
            1) kernel_action verify || : ;;
            2) kernel_action A || : ;;
            3) kernel_action B || : ;;
            4) kernel_action ota || : ;;
            5) run_logged_install ota-backup ota_save_before_update || : ;;
            6) menu_review_setup || :; continue ;;
            7) run_logged_install kernel-camera "${K2_PYTHON:-/usr/bin/python3}" -IBS "$INSTALLER_DIR/scripts/chamber_performance.py" ||
                warn 'Could not verify camera performance.' ;;
            0|b|B|q|Q) return 0 ;;
            *) continue ;;
        esac
        press_enter
    done
}

menu_kernel() {
    local action result indicator note checked_revision revision last
    [ "${K2_PRINTER_MODEL:-}" = F008 ] || return 1
    result=not_checked
    checked_revision=
    while :; do
        clear
        ui_heading 'K2 PLUS CUSTOM KERNEL'
        printf '\n'
        kernel_header summary
        printf '\n'
        if [ -n "$checked_revision" ]; then
            revision="$(kernel_check_revision)"
            [ "$revision" = "$checked_revision" ] || result=not_checked
        fi
        note=
        case "$result" in
            installed|installed_offline)
                indicator="$(state_installed)"
                if [ "$result" = installed_offline ]; then
                    note='Custom kernel matches this installer. Could not verify the latest compatible release.'
                fi ;;
            not_installed) indicator="$(state_not_installed)" ;;
            sync_required)
                indicator="$(c_yellow 'SYNC REQUIRED')"
                note='Custom kernel matches. Use option 1 to copy the matching firmware filesystem.' ;;
            available|new_installer)
                indicator="$(c_yellow 'UPDATE AVAILABLE')"
                if [ "$result" = new_installer ]; then
                    note='Update the installer from main menu 6 first, then check again.'
                else
                    note='Older custom build. Install the verified image from stock.'
                fi ;;
            *)
                indicator="$(c_dim 'NOT CHECKED')"
                case "$result" in
                    unknown) note='Unrecognized boot image. Leave the slots unchanged.' ;;
                    unsupported) note='No qualified custom kernel for this firmware.' ;;
                    not_checked) : ;;
                    *) note='Could not read the kernel status. Try the check again.' ;;
                esac ;;
        esac
        ui_menu_item 1 'Install or update custom kernel' "$indicator"
        [ -z "$note" ] || printf '     %s\n' "$note"
        ui_menu_item 2 'Switch kernels'
        ui_menu_item 3 'Check for kernel updates'
        printf '\n'
        ui_menu_item 4 'Prepare for Creality firmware update'
        ui_menu_item 5 'Advanced diagnostics'
        last=5
        if kernel_invoke trial-available >/dev/null 2>&1; then
            ui_menu_item 6 'Boot custom kernel once (keep stock as default)'
            last=6
        fi
        printf '\n  0. Back\n\nSelect [0-%s]: ' "$last"
        read_prompt action
        case "$action" in
            1)
                if kernel_action install; then
                    if [ "$result" != new_installer ]; then
                        result=$(kernel_action check-local) || result=failed
                        checked_revision="$(kernel_check_revision)"
                    fi
                else
                    result=not_checked
                fi ;;
            2) kernel_action switch || : ;;
            3)
                printf '\n  Checking for compatible custom kernel updates...\n'
                checked_revision="$(kernel_check_revision)"
                result=$(kernel_action check) || result=failed
                continue ;;
            4) kernel_prepare_firmware || : ;;
            5) menu_kernel_diagnostics; continue ;;
            6) [ "$last" = 6 ] || continue; kernel_action trial || : ;;
            0|b|B|q|Q) return 0 ;;
            *) continue ;;
        esac
        press_enter
    done
}
