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
    def test_install_retry_and_remove(self):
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
    worker = dict(monitor=True, batching=True, print_buffer=None,
                  idle_interval=1800 if os.environ["FAIL_VERIFY"] == "1" else 900)
    if os.environ["FAIL_VERIFY"] != "old-worker":
        worker["restart_window"] = 60
    if os.environ["FAIL_VERIFY"] not in ("old-worker", "v4"):
        worker["restart_handoff"] = 120
    if os.environ["FAIL_VERIFY"] not in ("old-worker", "v4", "v6"):
        worker["maintenance_revision"] = 7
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
mkdir -p state/clear-page-cache-after-restart config/custom klipper/klippy/extras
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
detect_printer_fw() { echo "$fw"; }
migration_catalog | awk -F'|' '$2=="memory-management"' > entries
test "$(wc -l < entries)" -eq 7
migration_catalog() { cat entries; }
pending_ids() { migration_pending_entries | cut -d'|' -f1 | paste -sd, -; }
v6=k2-plus-memory-allocation-stalls-v6
v7=k2-plus-memory-status-clock-v7
echo prior-id > "$MIGRATION_COMPLETED"
echo memory-management > "$MIGRATION_INSTALLED_SNAPSHOT"
echo memory-management > plan
test -z "$(migration_pending_components)"
if migration_repair_component memory-management; then exit 10; fi
memory_management_change install
is_memory_management
test -z "$(migration_pending_components)"
test ! -e state/memory-management/print-enabled
grep -qx k2-plus-memory-print-clear-v2 "$MIGRATION_COMPLETED"
grep -qx k2-plus-memory-idle-clear-v3 "$MIGRATION_COMPLETED"
grep -qx k2-plus-memory-firmware-clear-v4 "$MIGRATION_COMPLETED"
grep -qx k2-plus-memory-restart-handoff-v5 "$MIGRATION_COMPLETED"
grep -qx "$v6" "$MIGRATION_COMPLETED"
grep -qx "$v7" "$MIGRATION_COMPLETED"
grep -q 'Allocation stalls since boot' state/memory-management/page_cache.py
grep -qx 'HANDOFF_SECONDS = 120' klipper/klippy/extras/k2_memory.py
grep -qx 'RESTART_WINDOW = 60' state/memory-management/page_cache.py
grep -qx 'INTERVAL = 900' state/memory-management/page_cache.py
test "$(wc -l < restarts)" -eq 1
test -d state/clear-page-cache-after-restart
mkdir state/memory-management/disabled
printf '%s\n' prior-id k2-plus-memory-management-v1 > "$MIGRATION_COMPLETED"
echo '# older package' > state/memory-management/page_cache.py
for model in F012 F021; do
    K2_PRINTER_MODEL="$model"
    test -z "$(migration_pending_components)"
    if migration_repair_component memory-management; then exit 11; fi
done
K2_PRINTER_MODEL=F008
fw=unknown
test -z "$(migration_pending_components)"
if migration_repair_component memory-management; then exit 12; fi
grep -q older state/memory-management/page_cache.py
fw=1.1.8.0
test "$(migration_pending_components)" = memory-management
FAIL_RESTART=1
if migration_apply_components plan; then exit 13; fi
test "$(migration_pending_components)" = memory-management
FAIL_RESTART=0
FAIL_VERIFY=1
if migration_apply_components plan; then exit 14; fi
test "$(migration_pending_components)" = memory-management
if grep -qx k2-plus-memory-print-clear-v2 "$MIGRATION_COMPLETED"; then exit 16; fi
if grep -qx k2-plus-memory-idle-clear-v3 "$MIGRATION_COMPLETED"; then exit 18; fi
FAIL_VERIFY=0
migration_apply_components plan
test -z "$(migration_pending_components)"
is_memory_management
test ! -e state/memory-management/print-enabled
mkdir state/memory-management/print-enabled
# Users who already completed v1 and v2 get all subsequent refreshes together.
printf '%s\n' prior-id k2-plus-memory-management-v1 k2-plus-memory-print-clear-v2 > "$MIGRATION_COMPLETED"
sed 's/^INTERVAL = 900$/INTERVAL = 1800/' scripts/page_cache.py > state/memory-management/page_cache.py
test "$(pending_ids)" = "k2-plus-memory-idle-clear-v3,k2-plus-memory-firmware-clear-v4,k2-plus-memory-restart-handoff-v5,$v6,$v7"
test "$(migration_pending_components)" = memory-management
FAIL_VERIFY=1
if migration_apply_components plan; then exit 19; fi
test "$(migration_pending_components)" = memory-management
FAIL_VERIFY=0
migration_apply_components plan
grep -qx 'INTERVAL = 900' state/memory-management/page_cache.py
test -d state/clear-page-cache-after-restart
test -d state/memory-management/disabled
test -d state/memory-management/print-enabled
test -z "$(migration_pending_components)"
# Upgrading from v3 with restart clearing off must keep it off. A running
# v3 worker reports the correct idle interval but lacks restart support.
grep -Ev '^k2-plus-memory-(firmware-clear-v4|restart-handoff-v5|allocation-stalls-v6|status-clock-v7)$' "$MIGRATION_COMPLETED" > completed-v3
cat completed-v3 > "$MIGRATION_COMPLETED"
rmdir state/clear-page-cache-after-restart
echo '# v3 module' > klipper/klippy/extras/k2_memory.py
echo '# v3 helper' > state/memory-management/page_cache.py
test "$(pending_ids)" = "k2-plus-memory-firmware-clear-v4,k2-plus-memory-restart-handoff-v5,$v6,$v7"
FAIL_VERIFY=old-worker
if migration_apply_components plan; then exit 20; fi
test "$(pending_ids)" = "k2-plus-memory-firmware-clear-v4,k2-plus-memory-restart-handoff-v5,$v6,$v7"
FAIL_VERIFY=0
migration_apply_components plan
is_memory_management
test ! -e state/clear-page-cache-after-restart
test -d state/memory-management/disabled
test -d state/memory-management/print-enabled
grep -qx '# custom' config/printer.cfg
test -z "$(migration_pending_components)"
mkdir state/clear-page-cache-after-restart
# A stale running worker must keep both updates pending after file copy.
grep -Ev '^k2-plus-memory-(restart-handoff-v5|allocation-stalls-v6|status-clock-v7)$' "$MIGRATION_COMPLETED" > completed-v4
cat completed-v4 > "$MIGRATION_COMPLETED"
echo '# v4 module' > klipper/klippy/extras/k2_memory.py
echo '# v4 helper' > state/memory-management/page_cache.py
test "$(pending_ids)" = "k2-plus-memory-restart-handoff-v5,$v6,$v7"
FAIL_VERIFY=v4
if migration_apply_components plan; then exit 21; fi
test "$(pending_ids)" = "k2-plus-memory-restart-handoff-v5,$v6,$v7"
FAIL_VERIFY=0
migration_apply_components plan
is_memory_management
test -d state/clear-page-cache-after-restart
test -d state/memory-management/disabled
test -d state/memory-management/print-enabled
grep -qx '# custom' config/printer.cfg
test -z "$(migration_pending_components)"
# Upgrade an installed v5 helper. Failed restart or verification must
# leave v6 pending even when the file already matches on retry.
grep -Ev "^($v6|$v7)$" "$MIGRATION_COMPLETED" > completed-v5
cat completed-v5 > "$MIGRATION_COMPLETED"
echo '# v5 helper' > state/memory-management/page_cache.py
test "$(pending_ids)" = "$v6,$v7"
FAIL_RESTART=1
if migration_apply_components plan; then exit 22; fi
test "$(pending_ids)" = "$v6,$v7"
FAIL_RESTART=0
FAIL_VERIFY=1
if migration_apply_components plan; then exit 23; fi
test "$(pending_ids)" = "$v6,$v7"
FAIL_VERIFY=0
before=$(wc -l < restarts)
migration_apply_components plan
test "$(wc -l < restarts)" -eq "$((before + 1))"
test -z "$(migration_pending_components)"
grep -q 'Allocation stalls since boot' state/memory-management/page_cache.py
test -d state/clear-page-cache-after-restart
test -d state/memory-management/disabled
test -d state/memory-management/print-enabled
grep -qx '# custom' config/printer.cfg
# Existing v6 installations receive v7 through the updater, with retry on
# failed restart or stale running worker. Previously completed IDs stay complete.
grep -vxF "$v7" "$MIGRATION_COMPLETED" > completed-v6
cat completed-v6 > "$MIGRATION_COMPLETED"
echo '# v6 helper' > state/memory-management/page_cache.py
test "$(pending_ids)" = "$v7"
FAIL_RESTART=1
if migration_apply_components plan; then exit 24; fi
test "$(pending_ids)" = "$v7"
FAIL_RESTART=0
FAIL_VERIFY=v6
if migration_apply_components plan; then exit 25; fi
test "$(pending_ids)" = "$v7"
FAIL_VERIFY=0
migration_apply_components plan
test -z "$(migration_pending_components)"
grep -q 'status_clock=self.reactor.monotonic' klipper/klippy/extras/k2_memory.py
grep -q 'Deferred maintenance' state/memory-management/page_cache.py
test -d state/clear-page-cache-after-restart
test -d state/memory-management/disabled
test -d state/memory-management/print-enabled
migration_repair_component memory-management || exit 17
test -d state/memory-management/print-enabled
migration_mark_component_current memory-management
test "$(grep -c k2-plus-memory-management-v1 "$MIGRATION_COMPLETED")" -eq 1
test "$(grep -c k2-plus-memory-print-clear-v2 "$MIGRATION_COMPLETED")" -eq 1
test "$(grep -c k2-plus-memory-idle-clear-v3 "$MIGRATION_COMPLETED")" -eq 1
test "$(grep -c k2-plus-memory-firmware-clear-v4 "$MIGRATION_COMPLETED")" -eq 1
test "$(grep -c k2-plus-memory-restart-handoff-v5 "$MIGRATION_COMPLETED")" -eq 1
test "$(grep -cxF "$v6" "$MIGRATION_COMPLETED")" -eq 1
test "$(grep -cxF "$v7" "$MIGRATION_COMPLETED")" -eq 1
test -z "$(migration_pending_components)"
grep -qx prior-id "$MIGRATION_COMPLETED"
test -d state/memory-management/disabled
test "$(grep -c k2_memory.cfg config/custom/main.cfg)" -eq 1
memory_management_change remove
test ! -e state/memory-management/print-enabled
test ! -e klipper/klippy/extras/k2_memory.py
test -d state/clear-page-cache-after-restart
test -d state/memory-management/disabled
echo prior-id > "$MIGRATION_COMPLETED"
test -z "$(migration_pending_components)"
if migration_repair_component memory-management; then exit 15; fi
''', cwd=base, env=env, capture_output=True, text=True, timeout=120)
            self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
