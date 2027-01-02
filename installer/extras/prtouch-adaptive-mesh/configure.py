"""Install only the opt-in mesh helper and shared first-layer scanner."""
import hashlib
import json
import os
from pathlib import Path
import re
import sys
from urllib.request import urlopen

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
from ensure_included import add_include
from standard_mesh_grid import verify_standard_grid
from k2_prtouch_mesh import read_mode

# The Python finalizer and the compiled spiral must agree on the same grid.
STOCK = {
    "bed_mesh.py": "00a6c3c2da5938b28e29f562d07966c6854bf3657104245e8709c8a5d42ebec0",
    "probe.py": "d6917fc49e31088096151291d89c0f69292362bbc8d36ac16ef8f767d1cad0a4",
    "prtouch_v3_wrapper.cpython-39.so": "177f2cd0aeefb292b6c1da3d13b1d42ed2a29d30beb752f40f826345de7a870f",
}


def configure(model, cfg, klipper, status):
    custom = cfg / "custom"
    main = custom / "main.cfg"
    extras = klipper / "klippy/extras"
    if model not in ("F008", "F012", "F021"):
        raise ValueError("Unsupported printer model")
    if status is not None:
        if status["print_stats"]["state"] not in ("standby", "complete", "cancelled", "error"):
            raise ValueError("Wait until the printer is idle")
        loaded = status["configfile"]["config"]
        if "prtouch_v3" not in loaded or "cartographer" in loaded:
            raise ValueError("Load stock PR Touch before installing")
        if model == "F021":
            verify_standard_grid(status["configfile"]["settings"])
    # During an OTA repair Klipper can be offline until the shared final restart.
    printer = (cfg / "printer.cfg").read_text()
    if (not re.search(r"(?mi)^\s*\[prtouch_v3\]", printer)
            or re.search(r"(?mi)^\s*\[(?:mcu )?cartographer\]", printer)
            or (custom / "cartographer.cfg").exists()
            or (custom / ".cartographer-install-pending").exists()):
        raise ValueError("Stock PR Touch configuration required")
    for name, expected in STOCK.items():
        if hashlib.sha256((extras / name).read_bytes()).hexdigest() != expected:
            raise ValueError("Unverified stock %s. Leave saved mesh mode in place." % name)
    macros = ["start_print.cfg"]
    if model != "F008":
        macros.append("start_print_pro.cfg")
    includes = main.read_text().splitlines()
    for name in macros:
        if ("[include %s]" % name not in includes
                or "_PRTOUCH_ADAPTIVE_MESH" not in (custom / name).read_text()):
            raise ValueError("Update the managed START_PRINT macros first")
    read_mode(custom / "prtouch_mesh_mode.json")
    scanner = ROOT / "features/prime_tower"
    links = [(scanner / "prime_tower.py", extras / "prime_tower.py"),
             (HERE / "k2_prtouch_mesh.py", extras / "k2_prtouch_mesh.py"),
             (HERE / "prtouch_adaptive_mesh.cfg", custom / "prtouch_adaptive_mesh.cfg")]
    for source, target in links:
        if not source.is_file() or (os.path.lexists(target) and target.resolve() != source):
            raise ValueError("Review conflicting or missing managed file %s" % target)
    scan_cfg = custom / "prime_tower.cfg"
    if os.path.lexists(scan_cfg) and "[prime_tower]" not in scan_cfg.read_text().splitlines():
        raise ValueError("Review existing prime_tower.cfg")
    for source, target in links:
        if not target.is_symlink():
            target.symlink_to(source)
    if not scan_cfg.exists():
        with scan_cfg.open("xb") as dest:
            dest.write((scanner / scan_cfg.name).read_bytes())
    add_include(str(main), scan_cfg.name)
    add_include(str(main), "prtouch_adaptive_mesh.cfg")


if __name__ == "__main__":
    try:
        _, model, cfg, klipper, ota = sys.argv
        status = None
        if ota != "1":
            url = os.environ.get("MOONRAKER_URL", "http://127.0.0.1:7125")
            fields = "config,settings" if model == "F021" else "config"
            with urlopen(url.rstrip("/") + "/printer/objects/query?print_stats=state&configfile=" + fields,
                         timeout=5) as response:
                status = json.load(response)["result"]["status"]
        configure(model, Path(cfg), Path(klipper), status)
    except (ValueError, KeyError, OSError, TypeError) as exc:
        sys.exit("E: PR Touch adaptive mesh installation stopped: %s" % exc)
