# shellcheck shell=sh
# Select the macro profile before installing any part of the bundle.
macro_model=$(get_sn_mac.sh model) || exit 1
case "$macro_model" in
    F008) ;;
    F012|F021) macro_config_dir="${PRINTER_CFG_DIR:-$HOME/printer_data/config}" ;;
    *) echo "E: unsupported macro profile: $macro_model" >&2; exit 1 ;;
esac

# The shared templates use the single-Z helpers on both Pro and Standard.
require_macro_profile() {
    [ "$macro_model" != F008 ] || return 0
    if [ ! -f "$macro_config_dir/custom/start_print_pro.cfg" ] ||
       ! grep -q '^\[include start_print_pro\.cfg\]$' "$macro_config_dir/custom/main.cfg"; then
        echo "E: install the single-Z macro bundle with option 13 first" >&2
        return 1
    fi
}
