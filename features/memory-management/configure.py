"""Manage only the files owned by the optional K2 memory package."""
from pathlib import Path
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
from ensure_included import add_include
import page_cache


def replace(path, data):
    with tempfile.NamedTemporaryFile(dir=str(path.parent), delete=False) as f:
        tmp = Path(f.name)
        f.write(data)
    try:
        tmp.chmod(0o644)
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


def configure(action, cfg, klipper, state):
    custom = cfg / "custom"
    main = custom / "main.cfg"
    section = custom / "k2_memory.cfg"
    module = klipper / "klippy/extras/k2_memory.py"
    helper = state / "page_cache.py"
    selected = state / "selected"
    files = {module: Path(__file__).with_name(module.name).read_bytes(),
             helper: (ROOT / "scripts/page_cache.py").read_bytes(),
             section: b"[k2_memory]\n"}
    if action == "check":
        return (selected.is_dir()
                and all(not path.is_symlink() and path.read_bytes() == data
                        for path, data in files.items())
                and "[include custom/main.cfg]" in (cfg / "printer.cfg").read_text().splitlines()
                and "[include k2_memory.cfg]" in main.read_text().splitlines())
    if action not in ("install", "remove"):
        raise ValueError("Unknown memory management action")
    if not module.parent.is_dir() or not (cfg / "printer.cfg").is_file():
        raise RuntimeError("Missing Klipper or printer configuration")
    # A customized file must survive both refresh and removal.
    for path, data in files.items():
        if path.is_symlink() or (path.exists() and path.read_bytes() != data
                                 and (not selected.is_dir() or path == section)):
            raise RuntimeError("Conflicting file: %s" % path)
    if action == "remove":
        if not selected.is_dir():
            raise RuntimeError("Memory management is not installed")
        # An explicit uninstall ends consent to clear during printing.
        if (state / "print-enabled").is_dir():
            (state / "print-enabled").rmdir()
        add_include(str(main), section.name, commented=True)
        for path in files:
            path.unlink(missing_ok=True)
        selected.rmdir()
    else:
        for path in (helper, module):
            compile(files[path], str(path), "exec")
        custom.mkdir(exist_ok=True)
        selected.mkdir(parents=True, exist_ok=True)
        for path, data in files.items():
            replace(path, data)
        add_include(str(main), section.name)
        add_include(str(cfg / "printer.cfg"), "custom/main.cfg")
        if not configure("check", cfg, klipper, state):
            raise RuntimeError("Installation verification failed")
    module.with_suffix(".pyc").unlink(missing_ok=True)
    for path in (module.parent / "__pycache__").glob("k2_memory.*.pyc"):
        path.unlink()
    return True


if __name__ == "__main__":
    try:
        action, cfg, klipper, state = sys.argv[1:]
        if action != "check":
            page_cache.require_idle()
        if not configure(action, Path(cfg), Path(klipper), Path(state)):
            sys.exit(1)
    except (OSError, RuntimeError, ValueError, KeyError, TypeError) as exc:
        sys.exit("Memory management incomplete (%s)" % exc)
