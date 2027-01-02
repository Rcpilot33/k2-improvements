#!/bin/sh
# Read the installed printer firmware version from the upgrade log.

detect_installed_firmware() {
    local log="/mnt/UDISK/creality/userdata/log/upgrade-server.log"
    if [ -r "$log" ]; then
        grep -oE 'sys = [0-9]+(\.[0-9]+){3}[[:alnum:]_.+-]*' "$log" | tail -1 | awk '{print $3}'
    fi
}

# The two Standard trials share RC4's inspected hardware profile.
standard_trial_profile() {
    local board structure
    [ "$(detect_installed_firmware)" = 1.1.8.3 ] || return 1
    board=$(get_sn_mac.sh board 2>/dev/null) || return 1
    structure=$(get_sn_mac.sh structure_version 2>/dev/null) || return 1
    [ "$board" = CR0CN200400C10 ] && [ "$structure" = 0 ]
}

standard_adaptive_mesh_supported() { standard_trial_profile; }

standard_bed_assist_supported() {
    local cfg="${PRINTER_CFG_DIR:-$HOME/printer_data/config}"
    [ "${K2_PRINTER_MODEL:-}" = F021 ] &&
        [ ! -e "$cfg/custom/cartographer.cfg" ] &&
        [ ! -e "$cfg/custom/.cartographer-install-pending" ] &&
        ! grep -Eiq '^[[:space:]]*\[(mcu[[:space:]]+)?cartographer\]' "$cfg/printer.cfg" 2>/dev/null &&
        standard_trial_profile
}

# Coverage only. Never use a firmware list to authorize setup or OTA repairs.
# Use the installed version here, since an OTA image may still be waiting to install.
firmware_advisory() {
    local model="$1" fw="$2"
    case "$model:$fw" in
        F008:1.1.*.*.*) ;;  # Extra fields are outside the documented range.
        F008:1.1.*.*)
            if printer_fw_at_least "$fw" 1.1.3.13 && printer_fw_at_least 1.1.8.0 "$fw"; then
                return 0
            fi ;;
        F012:1.1.5.5|F012:1.1.8.3|F021:1.1.8.3) return 0 ;;
        F012:1.1.8.9|F012:1.1.8.16|F021:1.1.8.9|F021:1.1.8.16)
            warn "Firmware $fw on $model has only been reviewed offline. Keep a backup before continuing."
            return 0 ;;
        *:|*:unknown)
            warn 'Installed firmware is unknown. You can continue, but setup verification needs the installed version.'
            return 0 ;;
    esac
    warn "Firmware $fw is untested on $model. You can continue. Keep a backup and review the changes first."
    return 0
}

# Newer Standard images select different homing and heater profiles by
# structure_version. Our managed Klipper startup uses the base profile only.
check_firmware_profile() {
    local board structure
    case "$1:$2" in
        F021:1.1.5.5|F021:1.1.8.3) return 0 ;;
        F021:*|F012:1.1.8.9|F012:1.1.8.16) ;;
        F008:*|F012:*) return 0 ;;
        *) echo "Unsupported printer model: ${1:-unknown}" >&2; return 1 ;;
    esac
    board=$(get_sn_mac.sh board 2>/dev/null) || board=
    if [ "$board" != CR0CN200400C10 ]; then
        echo "Cannot verify the $1 profile on firmware ${2:-unknown}. Expected board CR0CN200400C10, found ${board:-unknown}." >&2
        return 1
    fi
    if [ "$1" = F021 ]; then
        structure=$(get_sn_mac.sh structure_version 2>/dev/null) || structure=
        if [ "$structure" != 0 ]; then
            echo "K2 Standard requires structure_version 0 for the base profile. Found ${structure:-unknown}. Setup and repairs are blocked." >&2
            return 1
        fi
    fi
}

detect_printer_fw() {
    local v model
    v=$(detect_installed_firmware)
    if [ -z "$v" ]; then
        model=${K2_PRINTER_MODEL:-$(get_sn_mac.sh model 2>/dev/null)} || model=
        if [ "$model" = F008 ]; then
            local img=$(ls /mnt/UDISK/creality/upgrade/CR0CN240110C10_ota_img_V*.img 2>/dev/null | tail -1)
            [ -n "$img" ] && v=$(echo "$img" | sed -nE 's/.*_V([0-9.]+)\.img$/\1/p')
        fi
    fi

    [ -n "$v" ] && echo "$v" || echo "unknown"
}

# Return success when a dotted numeric firmware version is at least the
# requested minimum. Unknown or malformed versions are never treated as new.
printer_fw_at_least() {
    awk -v current="$1" -v minimum="$2" 'BEGIN {
        if (current !~ /^[0-9]+(\.[0-9]+)*$/ || minimum !~ /^[0-9]+(\.[0-9]+)*$/)
            exit 1
        current_count = split(current, current_parts, ".")
        minimum_count = split(minimum, minimum_parts, ".")
        count = current_count > minimum_count ? current_count : minimum_count
        for (i = 1; i <= count; i++) {
            current_value = i <= current_count ? current_parts[i] : 0
            minimum_value = i <= minimum_count ? minimum_parts[i] : 0
            current_value += 0
            minimum_value += 0
            if (current_value > minimum_value)
                exit 0
            if (current_value < minimum_value)
                exit 1
        }
        exit 0
    }'
}
