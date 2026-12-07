"""Group the installed 3DO camera buttons in Fluidd."""
import importlib.util
import os
from pathlib import Path
import re
import sys
import uuid

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location(
    "layout_base", HERE.parent / "material-z-offsets/configure_fluidd_layout.py")
base = importlib.util.module_from_spec(spec)
spec.loader.exec_module(base)


MACROS = [name for config in ("nozzle_camera_3do.cfg", "nozzle_camera_video.cfg")
          for name in re.findall(r"^\[gcode_macro (NOZZLE_CAMERA_\w+)\]$",
                                 (HERE / config).read_text(), re.M)]


def merge_layout(namespace):
    basic = {"STATUS", "LIGHT_OFF", "LIGHT_STREAM", "LIGHT_ON", "FOCUS_AUTO", "FOCUS", "ZOOM",
             "VIDEO_MODE", "START_VIDEO", "STOP_VIDEO", "RESET_DEFAULTS"}
    for name in MACROS:
        suffix = name[len("NOZZLE_CAMERA_"):]
        group = "3DO Camera" if suffix in basic else "3DO Camera Tuning"
        category_id = str(uuid.uuid5(uuid.NAMESPACE_URL, "k2-improvements/fluidd/" + group))
        label = suffix.replace("_", " ").capitalize().replace("hz", " Hz")
        if suffix == "RESET_DEFAULTS":
            label = "Reset to defaults"
        namespace = base.merge_layout(namespace, group, category_id, name,
                                      label, "#2196F3", disabled_while_printing=False)
    return namespace


if __name__ == "__main__":
    try:
        base.configure(os.environ.get("MOONRAKER_URL", "http://127.0.0.1:7125"), merge_layout)
    except base.LayoutError as exc:
        sys.exit("Could not configure the 3DO camera groups in Fluidd: %s" % exc)
