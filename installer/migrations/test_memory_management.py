"""Run the real updater against a disposable K2 configuration and fake restart."""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[2]
BASH = shutil.which("bash") or "C:/Program Files/Git/bin/bash.exe"


@unittest.skipUnless(Path(BASH).is_file(), "bash required")
class MemoryUpgrade(unittest.TestCase):
    def test_fresh_install_and_restart_only_migration(self):
        with tempfile.TemporaryDirectory(prefix="k2-memory-management-") as d:
            base = Path(d)
            for name in ("installer/menus/update.sh", "installer/detect/features.sh",
                         "installer/menus/workflows.sh", "installer/migrations/catalog.sh",
                         "features/memory-management/configure.py",
                         "features/memory-management/k2_memory.py", "scripts/ensure_included.py"):
                path = base / name
                path.parent.mkdir(exist_ok=True, parents=True)
                path.write_bytes((ROOT / name).read_bytes().replace(b"/tmp/k2-", b"$TEST_DIR/k2-"))
            # Exercise the shipped verifier against a simulated running worker.
            helper = (ROOT / "scripts/page_cache.py").read_bytes()
            stub = b'''
import io
def require_idle(): pass
def urlopen(*args, **kwargs):
    worker = dict(restart_only=True, maintenance_revision=7 if os.environ["FAIL_VERIFY"] == "1" else 8)
    return io.StringIO(json.dumps({"result": {"status": {"k2_memory": worker}}}))
'''
            entry = b'if __name__ == "__main__":'
            self.assertIn(entry, helper)
            (base / "scripts/page_cache.py").write_bytes(helper.replace(entry, stub + entry))
            (base / "scripts/klippy_code_restart.sh").write_bytes(b'''
echo restart >> "$TEST_DIR/restarts"
test "$FAIL_RESTART" = 0
''')
            env = dict(os.environ, TEST_DIR=base.as_posix(), K2_PYTHON=Path(sys.executable).as_posix())
            run = subprocess.run([BASH, "-s"], input=r'''
set -eu
export INSTALLER_DIR="$TEST_DIR" MIGRATION_STATE_DIR="$TEST_DIR/state"
export KLIPPER_DIR="$TEST_DIR/klipper" PRINTER_CFG_DIR="$TEST_DIR/config"
export FAIL_RESTART=0 FAIL_VERIFY=0
mkdir -p state config/custom klipper/klippy/extras
echo '# custom' > config/printer.cfg
. installer/detect/features.sh
. installer/migrations/catalog.sh
. installer/menus/update.sh
. installer/menus/workflows.sh
migration_require_idle() { return 0; }
info() { echo "$*"; }
warn() { echo "$*" >&2; }
c_green() { echo "$*"; }
K2_PRINTER_MODEL=F008
fw=1.1.8.0
detect_installed_firmware() { echo "$fw"; }
migration_catalog | awk -F'|' '$2=="memory-management"' > entries
test "$(wc -l < entries)" -eq 8
migration_catalog() { cat entries; }
pending_ids() { migration_pending_entries | cut -d'|' -f1 | paste -sd, -; }
v8=k2-plus-memory-restart-only-v8
echo prior-id > "$MIGRATION_COMPLETED"
echo memory-management > "$MIGRATION_INSTALLED_SNAPSHOT"
echo memory-management > plan
test -z "$(migration_pending_components)"
if migration_repair_component memory-management; then exit 10; fi
test ! -e state/memory-management

# An existing restart-only preference opts into the hook even without the old package.
mkdir state/clear-page-cache-after-restart
for model in F012 F021; do
    K2_PRINTER_MODEL=$model
    test -z "$(pending_ids)"
    if migration_repair_component memory-management; then exit 11; fi
done
K2_PRINTER_MODEL=F008
fw=1.1.8.2
test -z "$(pending_ids)"
if migration_repair_component memory-management; then exit 12; fi
test ! -e state/memory-management
fw=1.1.8.0
test "$(pending_ids)" = "$v8"
FAIL_RESTART=1
if migration_apply_components plan; then exit 13; fi
test "$(pending_ids)" = "$v8"
FAIL_RESTART=0
FAIL_VERIFY=1
if migration_apply_components plan; then exit 14; fi
test "$(pending_ids)" = "$v8"
FAIL_VERIFY=0
migration_apply_components plan
is_memory_management
test -z "$(pending_ids)"
grep -qx "$v8" "$MIGRATION_COMPLETED"
test -d state/clear-page-cache-after-restart
test ! -e state/memory-management/print-enabled

# Previously completed v7, restart preference off. Obsolete timer flags
# must never enable the new preference or install a scheduled worker.
rmdir state/clear-page-cache-after-restart
mkdir state/memory-management/print-enabled state/memory-management/disabled
grep -vxF "$v8" "$MIGRATION_COMPLETED" > completed-v7
cat completed-v7 > "$MIGRATION_COMPLETED"
echo '# old' > state/memory-management/page_cache.py
test "$(pending_ids)" = "$v8"
before=$(wc -l < restarts)
migration_apply_components plan
test "$(wc -l < restarts)" -eq "$((before + 1))"
test -z "$(pending_ids)"
test ! -e state/clear-page-cache-after-restart
grep -qx prior-id "$MIGRATION_COMPLETED"
grep -qx k2-plus-memory-status-clock-v7 "$MIGRATION_COMPLETED"
test "$(grep -cx "$v8" "$MIGRATION_COMPLETED")" -eq 1
grep -qx '# custom' config/printer.cfg
test "$(grep -c k2_memory.cfg config/custom/main.cfg)" -eq 1
if grep -qE 'LogBatch|print-enabled' klipper/klippy/extras/k2_memory.py state/memory-management/page_cache.py; then exit 15; fi

# Fresh explicit activation, then a second application without duplicate includes.
memory_management_configure remove
echo prior-id > "$MIGRATION_COMPLETED"
test -z "$(pending_ids)"
memory_restart_install
is_memory_management
test -z "$(pending_ids)"
test "$(grep -cx "$v8" "$MIGRATION_COMPLETED")" -eq 1
test "$(grep -cx '\[include k2_memory.cfg\]' config/custom/main.cfg)" -eq 1
''', cwd=base, env=env, capture_output=True, text=True, timeout=120)
            self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
