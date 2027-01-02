"""Group one-click PR Touch controls while keeping MODE available in the console."""
import importlib.util
import os
from pathlib import Path
import sys
import uuid


spec = importlib.util.spec_from_file_location(
    "layout_base", Path(__file__).resolve().parent.parent / "material-z-offsets/configure_fluidd_layout.py")
base = importlib.util.module_from_spec(spec)
spec.loader.exec_module(base)

GROUP = "PR Touch Mesh"
CATEGORY_ID = str(uuid.uuid5(uuid.NAMESPACE_URL, "k2-improvements/fluidd/prtouch-mesh"))
BUTTONS = {
    "PR_TOUCH_MESH_ADAPTIVE": ("Adaptive", "#26A69A"),
    "PR_TOUCH_MESH_SAVED": ("Saved", "#2196F3"),
    "PR_TOUCH_MESH_TOGGLE": ("Toggle", "#FF9800"),
    "PR_TOUCH_MESH_STATUS": ("Status", "#90A4AE"),
}
MODE = "PR_TOUCH_MESH_MODE"


def merge_layout(namespace):
    original = namespace
    for name, (label, color) in BUTTONS.items():
        namespace = base.merge_layout(namespace, GROUP, CATEGORY_ID, name, label, color,
                                      disabled_while_printing=name != "PR_TOUCH_MESH_STATUS")
    macros = namespace["macros"]
    group_id = next(c["id"] for c in macros["categories"]
                    if c.get("id") and str(c.get("name")).casefold() == GROUP.casefold())
    by_name = {str(m.get("name")).upper(): m for m in macros["stored"]}
    for item in original.get("macros", {}).get("stored", []):
        name = str(item.get("name")).upper()
        if name in BUTTONS and item.get("color"):
            by_name[name]["color"] = item["color"]
    for name in BUTTONS:
        by_name[name].setdefault("visible", True)
    if MODE not in by_name:
        by_name[MODE] = {"name": MODE}
        macros["stored"].append(by_name[MODE])
    # Keep the parameterized command for console users without a fifth dropdown.
    by_name[MODE].update(visible=False, categoryId=group_id)
    return namespace


if __name__ == "__main__":
    try:
        base.configure(os.environ.get("MOONRAKER_URL", "http://127.0.0.1:7125"), merge_layout)
    except base.LayoutError as exc:
        sys.exit("Could not configure PR Touch Mesh in Fluidd: %s" % exc)
