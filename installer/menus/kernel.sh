#!/bin/sh
# No kernel setup runs on installer startup, install or update.
kernel_action() {
    local probe_mode
    [ "${K2_PRINTER_MODEL:-}" = F008 ] || return 1
    probe_mode=cartographer
    case "$1" in
        install|A|B|verify|prepare-check|prepare)
            if ! is_cartographer; then
                if [ "$1" = install ] || has_cartographer_configuration; then
                    warn 'This action requires a complete Cartographer setup.'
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

menu_kernel() {
    local action result indicator note checked_revision revision
    [ "${K2_PRINTER_MODEL:-}" = F008 ] || return 1
    result=not_checked
    checked_revision=
    while :; do
        clear
        ui_heading 'K2 PLUS KERNEL AND FIRMWARE'
        printf '\n'
        kernel_action status || warn 'Cannot determine boot state. Leave firmware and boot settings alone.'
        printf '\n  Switching also works with two verified stock 1.1.8.0 slots.\n'
        printf '  After switching, choose a Linux reboot or a manual power cycle.\n\n'
        if [ -n "$checked_revision" ]; then
            revision="$(kernel_check_revision)"
            [ "$revision" = "$checked_revision" ] || result=not_checked
        fi
        note=
        case "$result" in
            installed|installed_offline)
                indicator="$(state_installed)"
                if [ "$result" = installed_offline ]; then
                    note='B matches this installer. Could not verify the latest compatible release.'
                fi ;;
            not_installed) indicator="$(state_not_installed)" ;;
            available|new_installer)
                indicator="$(c_yellow 'UPDATE AVAILABLE')"
                if [ "$result" = new_installer ]; then
                    note='Update the installer from main menu 6 first, then check again.'
                else
                    note='B contains an older custom build. Install the verified image from stock A.'
                fi ;;
            *)
                indicator="$(c_dim 'NOT CHECKED')"
                case "$result" in
                    unknown) note='Unrecognized bootB image. Leave the slots unchanged.' ;;
                    unsupported) note='No kernel check is available for this firmware.' ;;
                    not_checked) : ;;
                    *) note='Could not read the kernel status. Try the check again.' ;;
                esac ;;
        esac
        ui_menu_item 1 'Install or update custom kernel on B (Cartographer)' "$indicator"
        [ -z "$note" ] || printf '     %s\n' "$note"
        ui_menu_item 2 'Verify both slots and the probe'
        ui_menu_item 3 'Select slot A for the next boot'
        ui_menu_item 4 'Select slot B for the next boot'
        printf '\n  Creality firmware changes\n'
        ui_menu_item 5 'Save current setup before a firmware change'
        ui_menu_item 6 'Check firmware update destination'
        ui_menu_item 7 'Back up setup and prepare stock A'
        ui_menu_item 8 'Review setup and restore saved settings'
        printf '\n  Choose Creality firmware on the printer or via USB.\n'
        printf '\n'
        ui_menu_item 9 'Check for custom kernel updates'
        printf '\n  0. Back\n\nSelect [0-9]: '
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
            2) kernel_action verify || : ;;
            3) kernel_action A || : ;;
            4) kernel_action B || : ;;
            5) run_logged_install ota-backup ota_save_before_update || : ;;
            6) kernel_action ota || : ;;
            7)
                if kernel_action prepare-check && run_logged_install ota-backup ota_save_before_update; then
                    kernel_action prepare || :
                else
                    warn 'Preparation stopped. No boot settings changed.'
                fi ;;
            8) menu_review_setup || :; continue ;;
            9)
                printf '\n  Checking bootB and compatible custom kernel updates...\n'
                checked_revision="$(kernel_check_revision)"
                result=$(kernel_action check) || result=failed
                continue ;;
            0|b|B|q|Q) return 0 ;;
            *) continue ;;
        esac
        press_enter
    done
}
