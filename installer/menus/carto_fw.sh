#!/bin/sh
# Cartographer probe firmware tools sub-menu.
#
# Normal firmware flashing uses the bundled flash.py:
#   features/cartographer/firmware/flash.py
#
# flash.py uses the normal USB/Katapult path:
#   - detects Cartographer runtime USB device 1d50:614e
#   - enters Katapult bootloader automatically
#   - detects V3/V4 hardware
#   - presents bundled firmware choices
#   - flashes and verifies
#
# This is excluded from "Install all" because firmware flashing should only be
# done by explicit user choice.
#
# DFU is a separate recovery-only path. True STM32 DFU appears as 0483:df11
# and requires manual BOOT0/RESET pad access. The bundled Python writer reuses
# the same PyUSB and system libusb backend as flash.py.

menu_carto_fw() {
    while :; do
        clear
        local usb_state
        usb_state="$(detect_carto_usb_state)"

        ui_heading 'CARTOGRAPHER FIRMWARE TOOLS'
        printf '\n'
        printf '  USB status : %s\n\n' "${usb_state:-unknown}"

        printf '%s\n' "$(c_yellow 'Firmware flashing is manual/explicit only. It is not part of the Cartographer setup installer.')"
        printf '%s\n' "$(c_dim 'Normal flashing uses bundled flash.py and the USB/Katapult path.')"
        printf '%s\n\n' "$(c_dim 'DFU should be used as recovery-only if normal USB/Katapult flashing cannot communicate with the probe.')"

        printf '  1. Show normal USB/Katapult flashing notes\n'
        printf '  2. Launch flash.py using normal USB/Katapult path\n'
        printf '  3. Launch DFU recovery (manual V3/V4 selection)\n'
        printf '  4. Show DFU recovery notes\n'
        printf '  0. Back\n\n'
        printf 'Select [0-4]: '
        read_prompt c
        case "$c" in
            1) carto_fw_show_katapult_notes ;;
            2) carto_fw_launch ;;
            3) carto_fw_dfu_launch ;;
            4) carto_fw_show_dfu_notes ;;
            0|b|B|q|Q) return ;;
            *) ;;
        esac
    done
}

detect_carto_usb_state() {
    if command -v lsusb >/dev/null 2>&1; then
        if lsusb | grep -qi '1d50:614e'; then
            echo "Cartographer runtime USB detected (1d50:614e)"
            return
        fi

        if lsusb | grep -qi '1d50:6177'; then
            echo "Katapult bootloader detected (1d50:6177)"
            return
        fi

        if lsusb | grep -qi '0483:df11'; then
            echo "STM32 DFU recovery mode detected (0483:df11)"
            return
        fi
    fi

    echo "not detected"
}

carto_fw_show_katapult_notes() {
    clear
    cat <<'EOF'

=== Cartographer normal firmware flash: USB/Katapult ===

This is the normal firmware flashing path for this installer.

The bundled flash.py does not require the Cartographer to be manually placed
into STM32 DFU mode. It starts from the normal Cartographer USB runtime device
or from Katapult bootloader mode.

Expected USB states:

  Normal Cartographer runtime : 1d50:614e
  Katapult bootloader         : 1d50:6177

Tested behavior:

  1. Connect the Cartographer to the K2 by USB.
  2. Launch flash.py from this menu.
  3. flash.py detects the Cartographer runtime USB device.
  4. flash.py enters Katapult bootloader automatically.
  5. flash.py detects V3/V4 hardware.
  6. flash.py presents bundled firmware choices.
  7. flash.py flashes and verifies the selected firmware.
  8. The probe should return to normal runtime mode.

V4 defaults to 6.2.0 Full. Select 6.3.0 only for a confirmed V4.2 if you
want to use its onboard accelerometer. Input-shaper settings are unchanged.

After flashing, verify the probe is visible:

  lsusb | grep -i cartographer

If the probe does not reappear, unplug/replug the Cartographer USB or
power-cycle the printer.

K2 Plus restart note:
Protected SAVE_CONFIG completes its stock restart, waits for K2 motor readiness,
then requests one guarded firmware restart.
Installers that replace Klippy Python code add a guarded host-process reload
before that reset. Power-cycle before G28 if the protected sequence fails.

EOF
    press_enter
}

carto_fw_show_dfu_notes() {
    clear
    cat <<'EOF'

=== Cartographer DFU recovery notes ===

DFU should be used as recovery-only.

Use DFU only if the normal USB/Katapult flash path cannot communicate with the
probe.

The bundled flash.py does not flash true STM32 DFU mode.

True STM32 DFU appears in lsusb as:

  0483:df11 STMicroelectronics STM Device in DFU Mode

Entering DFU mode requires physical access to the probe BOOT0/RESET pads or
BOOT0/3V3 pads depending on the Cartographer version.

Once the probe is manually placed into DFU mode, the bundled Python/libusb
writer can perform the recovery. This remains a separate path from flash.py.

The DFU recovery menu requires you to select V3 or V4 manually. True DFU mode
does not provide the normal Katapult hardware-identification protocol.

The recovery path uses only the checksum-verified combined USB images bundled
with this installer. It does not download firmware. Combined images contain
both Katapult and Cartographer firmware and are flashed at 0x08000000.
V4 recovery offers 6.2.0 Full or Lite. A 6.0.0 legacy option is available.
V3 recovery offers 6.1.0 Full or Lite, with 5.1.0 available for rollback.

EOF
    press_enter
}

carto_fw_dfu_launch() {
    local recovery="$INSTALLER_DIR/features/cartographer/firmware/dfu/recover.sh"
    if [ ! -f "$recovery" ]; then
        warn "DFU recovery script not found: $recovery"
        press_enter
        return
    fi
    ensure_path
    sh "$recovery"
    press_enter
}

carto_fw_launch() {
    local flash_py="$INSTALLER_DIR/features/cartographer/firmware/flash.py"

    if [ ! -f "$flash_py" ]; then
        warn "flash.py not found: $flash_py"
        press_enter
        return
    fi

    clear
    printf '\n%s\n' "$(c_yellow 'Final check - is the Cartographer connected by USB?')"
    printf '  flash.py will detect the probe and enter Katapult bootloader automatically when possible.\n'
    printf '  Only connect one Cartographer or similar Klipper/OpenMoko USB device while flashing.\n\n'

    local usb_state
    usb_state="$(detect_carto_usb_state)"

    printf 'Current USB status: %s\n\n' "$usb_state"

    if [ "$usb_state" = "not detected" ]; then
        warn "No Cartographer USB device detected."
        printf '\n'
        printf 'Connect the Cartographer by USB and try again.\n\n'
        press_enter
        return
    fi

    if ! confirm "Is the Cartographer connected and ready to flash firmware?"; then
        return
    fi

    info "running $flash_py"
    ensure_path

    python3 "$flash_py"
    flash_status=$?

    if [ "$flash_status" -eq 0 ]; then
        printf '\n%s\n' "$(c_green 'flash.py exited cleanly.')"
        printf '\n'
        printf 'Verify the probe returned to normal USB runtime mode:\n\n'
        printf '  lsusb | grep -i cartographer\n\n'
        printf 'If the probe does not reappear, unplug/replug the Cartographer USB or power-cycle the printer.\n\n'
        printf '%s\n' '--- Protected restart after Cartographer flash ---'
        printf 'Reloading Klippy code, any prepared plugin, and the newly flashed Cartographer firmware.\n\n'
        if sh "$INSTALLER_DIR/scripts/klippy_code_restart.sh"; then
            printf '\n%s\n' "$(c_green 'Protected firmware restart completed successfully.')"
            printf 'Reopen Cartographer tools to verify the new firmware version, then recalibrate.\n\n'
        else
            printf '\n%s\n' "$(c_red 'Protected firmware restart failed.')"
            printf 'Power-cycle the printer before G28, calibration, or attempting a print.\n\n'
        fi
    elif [ "$flash_status" -eq 2 ]; then
        printf '\n%s\n\n' "$(c_yellow 'Firmware flashing cancelled; no protected restart was requested.')"
    elif [ "$flash_status" -eq 3 ]; then
        printf '\n%s\n' "$(c_yellow 'Firmware preflight/selection refused; no firmware was written.')"
        printf 'Review the prerequisite or selection message above. No protected restart or DFU recovery is requested.\n\n'
    elif [ "$flash_status" -eq 4 ]; then
        warn 'No firmware was written, but the probe could not exit Katapult cleanly.'
        printf 'Unplug/replug the probe or power-cycle before continuing.\n'
        printf 'This was not a failed firmware write; no automatic DFU recovery or restart is requested.\n\n'
    else
        warn "flash.py exited non-zero"
        printf '\n'
        printf 'Firmware was not flashed or was not verified successfully.\n'
        printf 'Do not continue with Cartographer setup until the firmware flash completes cleanly.\n\n'
        printf 'Check that the Cartographer is connected by USB and try again.\n\n'
        if confirm "Open the manual V3/V4 DFU recovery menu?"; then
            carto_fw_dfu_launch
            return
        fi
    fi

    press_enter
}
