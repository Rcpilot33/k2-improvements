# shellcheck shell=sh
# Mesh bounds are in probe coordinates. With Stranula's 5.8 mm spacers,
# the stock Y endstops (-6.2 Plus, -6.5 Pro, -3 Standard) become -0.4, -0.7 and 2.8.
CARTO_MODEL=$(get_sn_mac.sh model) || return 1
case "$CARTO_MODEL" in
    F008)
        MESH_ZERO_REFERENCE='175, 175'
        STRANULA_MESH_MAX='340, 330'
        JIMMYV_MESH_MAX='345, 340'
        STRANULA_Y_HOME=-0.4 ;;
    F012)
        MESH_ZERO_REFERENCE='150, 150'
        STRANULA_MESH_MAX='290, 280'
        JIMMYV_MESH_MAX='295, 290'
        STRANULA_Y_HOME=-0.7 ;;
    F021)
        MESH_ZERO_REFERENCE='130, 130'
        STRANULA_MESH_MAX='250, 240'
        JIMMYV_MESH_MAX='255, 250'
        # F021 stock -3.0 plus the 5.8 mm Stranula spacers.
        STRANULA_Y_HOME=2.8 ;;
    *) echo 'E: no Cartographer mesh limits for this printer model' >&2; return 1 ;;
esac

# Render the managed Stranula baseline for the detected model and USB port.
render_cartographer_config() {
    sed -e "s|^serial: /dev/cartographer$|serial: $2|" \
        -e "s|^zero_reference_position: .*|zero_reference_position: $MESH_ZERO_REFERENCE|" \
        -e "s|^mesh_max: .*|mesh_max: ${STRANULA_MESH_MAX}|" \
        -e "/^\[stepper_y\]$/,/^\[/s|^position_endstop: .*|position_endstop: $STRANULA_Y_HOME|" \
        -e "/^\[stepper_y\]$/,/^\[/s|^position_min: .*|position_min: $STRANULA_Y_HOME|" "$1" || return 1
    if [ "$CARTO_MODEL" != F008 ]; then
        cat "$(dirname "$1")/home_z_pro.cfg"
    fi
}
