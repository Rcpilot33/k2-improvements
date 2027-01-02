"""Verify restored printer registrations through the local read-only API."""
import json
import os
import sys
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
from standard_mesh_grid import verify_standard_grid


def query(path):
    with urllib.request.urlopen("http://127.0.0.1:7125" + path, timeout=5) as response:
        return json.load(response)["result"]


OPTION_COMMANDS = {
    "3do-camera": "NOZZLE_CAMERA_VIDEO_MODE",
    "global-touch-offsets": "GLOBAL_Z_OFFSETS_CARTO",
    "global-prtouch-offsets": "GLOBAL_Z_OFFSETS_NO_CARTO",
    "material-z-offsets": "MATERIAL_Z_OFFSETS",
    "kamp-adaptive-purge": "LINE_PURGE",
    "prtouch-adaptive-mesh": "PR_TOUCH_MESH_TOGGLE",
}


def verify_prtouch_mesh(request=query):
    status = request("/printer/objects/query?k2_prtouch_mesh&probe&prime_tower")["status"]
    mode = status.get("k2_prtouch_mesh", {}).get("mode")
    if mode not in ("ADAPTIVE", "SAVED") or "prime_tower" not in status or "probe" not in status:
        raise ValueError("PR Touch mesh mode, probe or first-layer scanner unavailable")
    if status["k2_prtouch_mesh"].get("grid_version") != 3:
        raise ValueError("Updated PR Touch grid handler is not loaded")
    if os.environ.get("K2_PRINTER_MODEL") == "F021":
        # OTA repairs can run offline. Check the effective grid after restart.
        live = request("/printer/objects/query?configfile=settings")["status"]
        verify_standard_grid(live["configfile"]["settings"])
    commands = {key.upper() for key in request("/printer/gcode/help")}
    missing = {"PR_TOUCH_MESH_" + suffix for suffix in ("ADAPTIVE", "SAVED", "TOGGLE", "STATUS", "MODE")} - commands
    if missing:
        raise ValueError("Missing PR Touch mesh commands: " + ", ".join(sorted(missing)))


def verify_preparation(request=query):
    status = request("/printer/objects/query?k2_prtouch_version_compat")["status"]
    compat = status.get("k2_prtouch_version_compat") or {}
    if (any(compat.get(key) is not True
            for key in ("installed", "reported", "config_reported", "object_registered"))
            or compat.get("native_section") is not False or compat.get("driver_loaded") is not False):
        raise ValueError("Cartographer print preparation is unavailable. Check k2_prtouch_version_compat.")


def verify_standard_assist(request=query):
    commands = {key.upper() for key in request("/printer/gcode/help")}
    if not {"BED_ASSIST", "M191", "K2_M191_SETTINGS"} <= commands:
        raise ValueError("K2 Standard Bed Assist editor or fan macro unavailable")
    state = request("/printer/objects/query?k2_standard_bed_assist&k2_start_print_fast_stop")["status"]
    if (state.get("k2_standard_bed_assist", {}).get("version") != 1 or
            not state.get("k2_start_print_fast_stop", {}).get("active")):
        raise ValueError("K2 Standard Bed Assist or Fast Stop is not active")


def verify(setup, options=(), request=query):
    if request("/printer/info").get("state") != "ready":
        raise ValueError("Klipper has not reached Ready")
    commands = {key.upper() for key in request("/printer/gcode/help")}
    required = {"START_PRINT", "M191" if os.environ.get("K2_PRINTER_MODEL") == "F021" else "BED_ASSIST"}
    required.update(OPTION_COMMANDS[option] for option in options if option in OPTION_COMMANDS)
    updaters = {"fluidd"}
    if setup == "cartographer":
        required.update(("A62_CARTO_LIST_MODELS", "A63_CARTO_INFO"))
        updaters.add("cartographer")
    missing = required - commands
    if missing:
        raise ValueError("missing Klipper macros: {}. Check the active includes and Klipper log."
                         .format(", ".join(sorted(missing))))
    if "prtouch-adaptive-mesh" in options:
        verify_prtouch_mesh(request)
    versions = request("/machine/update/status?refresh=false")["version_info"]
    missing = updaters.difference(versions)
    if missing:
        raise ValueError("missing Moonraker updaters: {}. Check the updater includes and Moonraker log."
                         .format(", ".join(sorted(missing))))
    if setup == "cartographer":
        status = request("/printer/objects/query?k2_cartographer_touchscreen=installed&probe=z_offset")["status"]
        if (status.get("k2_cartographer_touchscreen", {}).get("installed") is not True
                or status.get("probe", {}).get("z_offset") is None):
            raise ValueError("Cartographer touchscreen live Z offset is unavailable. Check the active include and Klipper log.")
        verify_preparation(request)


if __name__ == "__main__":
    try:
        if sys.argv[1] == "--standard-assist":
            verify_standard_assist()
        elif sys.argv[1] == "--preparation":
            verify_preparation()
        elif sys.argv[1] == "--prtouch-mesh":
            verify_prtouch_mesh()
        else:
            verify(sys.argv[1], sys.argv[2:])
    except (OSError, KeyError, ValueError, TypeError) as error:
        sys.exit("Verification pending: {}".format(error))
