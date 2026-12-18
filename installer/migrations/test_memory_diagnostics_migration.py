"""Exercise the feature installer and real migration planner in a disposable tree."""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[2]
BASH = shutil.which("bash") or "C:/Program Files/Git/bin/bash.exe"
UPDATE = "memory-diagnostics-transient-recovery-v1"
PRIOR = ["memory-diagnostics-disconnect-v1", "audit-memory-diagnostics-worker-v1"]


@unittest.skipUnless(Path(BASH).is_file(), "bash required")
class RecorderUpgrade(unittest.TestCase):
    def run_shell(self, body, model="F008"):
        with tempfile.TemporaryDirectory(prefix="k2-memory-update-") as tmp:
            base = Path(tmp)
            for name in ("installer/detect/features.sh", "installer/migrations/catalog.sh",
                         "installer/menus/update.sh", "features/memory-diagnostics/install.sh",
                         "features/memory-diagnostics/memory_diagnostics.py",
                         "features/memory-diagnostics/memory_diagnostics.cfg",
                         "scripts/ensure_included.py"):
                dest = base / name
                dest.parent.mkdir(parents=True, exist_ok=True)
                # Avoid any collision with a shared protected restart marker.
                data = (ROOT / name).read_bytes().replace(b"/tmp/k2-", b"$TEST_DIR/k2-")
                dest.write_bytes(data)
            (base / "scripts/klippy_code_restart.sh").write_bytes(b'''
echo restart >> "$TEST_DIR/restarts"
test "$FAIL" = 0 || exit 1
if [ "$BREAK" = 1 ]; then
    mv "$KLIPPER_DIR/klippy/extras/memory_diagnostics.py" "$TEST_DIR/missing.py"
fi
''')
            script = r'''
set -eu
export INSTALLER_DIR="$TEST_DIR" MIGRATION_STATE_DIR="$TEST_DIR/state"
export PRINTER_CFG_DIR="$TEST_DIR/config" KLIPPER_DIR="$TEST_DIR/klipper"
export FAIL=0 BREAK=0 K2_DEFER_FIRMWARE_RESTART=0
extras="$KLIPPER_DIR/klippy/extras"
custom="$PRINTER_CFG_DIR/custom"
mkdir -p "$MIGRATION_STATE_DIR" "$custom" "$extras"
. installer/detect/features.sh
. installer/migrations/catalog.sh
. installer/menus/update.sh
migration_catalog | awk -F'|' '$2=="memory-diagnostics"' > rows
migration_catalog() { cat rows; }
migration_require_idle() { return 0; }
warn() { echo "$*" >&2; }
info() { echo "$*"; }
c_green() { echo "$*"; }
echo memory-diagnostics > plan
echo memory-diagnostics > "$MIGRATION_INSTALLED_SNAPSHOT"
legacy() {
    printf '[include custom/main.cfg]\n' > config/printer.cfg
    printf '[include memory_diagnostics.cfg]\n' > "$custom/main.cfg"
    printf '[memory_diagnostics]\ninterval: 19\n' > "$custom/memory_diagnostics.cfg"
    cp "$custom/memory_diagnostics.cfg" saved.cfg
    echo '# previous recorder' > "$extras/memory_diagnostics.py"
    printf '%s\n' "$PREVIOUS" > "$MIGRATION_COMPLETED"
}
''' + body
            env = dict(os.environ, TEST_DIR=base.as_posix(), K2_PRINTER_MODEL=model,
                       K2_PYTHON=Path(sys.executable).as_posix(), PREVIOUS="\n".join(PRIOR),
                       UPDATE=UPDATE, OTA_REVIEW_ACTIVE="0", OTA_OPTIONS="")
            result = subprocess.run([BASH, "-c", script], cwd=base, env=env,
                                    capture_output=True, text=True, timeout=45)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            completed = base / "state/completed-migrations"
            return completed.read_text().splitlines() if completed.exists() else []

    def test_fresh_opt_in(self):
        self.assertEqual(self.run_shell(r'''
test -z "$(migration_pending_components)"
sh features/memory-diagnostics/install.sh
is_memory_diagnostics
migration_mark_component_current memory-diagnostics
test "$(cat restarts)" = restart
test -z "$(migration_pending_components)"
'''), PRIOR + [UPDATE])

    def test_completed_old_ids_upgrade_once_preserving_config_and_retry(self):
        for model in ("F008", "F012"):
            with self.subTest(model=model):
                self.assertEqual(self.run_shell(r'''
legacy
test "$(migration_pending_entries | cut -d'|' -f1)" = "$UPDATE"
test "$(migration_pending_components)" = memory-diagnostics
FAIL=1
if migration_apply_components plan; then exit 20; fi
test "$(migration_pending_components)" = memory-diagnostics
FAIL=0
migration_apply_components plan
cmp saved.cfg "$custom/memory_diagnostics.cfg"
cmp features/memory-diagnostics/memory_diagnostics.py "$extras/memory_diagnostics.py"
test "$(grep -c memory_diagnostics.cfg "$custom/main.cfg")" = 1
test -z "$(migration_pending_components)"
migration_mark_component_current memory-diagnostics
test "$(grep -c restart restarts)" = 2
''', model), PRIOR + [UPDATE])

    def test_incomplete_after_restart_stays_unacknowledged(self):
        self.assertEqual(self.run_shell(r'''
legacy
BREAK=1
if migration_apply_components plan; then exit 30; fi
test "$(migration_pending_components)" = memory-diagnostics
'''), PRIOR)

    def test_stale_plan_does_not_install_or_reactivate_removed_recorder(self):
        self.assertEqual(self.run_shell(r'''
test -z "$(migration_pending_components)"
if migration_repair_component memory-diagnostics; then exit 40; fi
test ! -f restarts
test ! -e "$custom/memory_diagnostics.cfg"
test ! -e "$extras/memory_diagnostics.py"
legacy
echo '#[include memory_diagnostics.cfg]' > "$custom/main.cfg"
test -z "$(migration_pending_components)"
if migration_repair_component memory-diagnostics; then exit 41; fi
test ! -f restarts
cmp saved.cfg "$custom/memory_diagnostics.cfg"
'''), PRIOR)

    def test_unknown_model_skips_even_installed_recorder(self):
        self.assertEqual(self.run_shell(r'''
legacy
test -z "$(migration_pending_components)"
if migration_repair_component memory-diagnostics; then exit 50; fi
test ! -f restarts
grep -q 'previous recorder' "$extras/memory_diagnostics.py"
''', "unsupported"), PRIOR)


if __name__ == "__main__":
    unittest.main()
