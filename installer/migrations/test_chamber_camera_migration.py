"""Run the real camera migration planner against a disposable receipt directory."""
import os
from itertools import product
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[2]
BASH = shutil.which("bash") or "C:/Program Files/Git/bin/bash.exe"
FIRST = "stock-chamber-camera-continuous-v1"
RECOVERY = "stock-chamber-camera-recovery-v1"
ARM = "stock-chamber-camera-arm-stat-v1"
TIMING = "stock-chamber-camera-timing-v1"
BOUNDARY = "stock-chamber-camera-boundary-v1"
QUEUE = "stock-chamber-camera-queue-v1"
BOOT = "stock-chamber-camera-boot-v1"
PROCESS_SCAN = "stock-chamber-camera-process-scan-v1"
WEBRTC = "stock-chamber-camera-webrtc-start-v1"
CATCHUP = "stock-chamber-camera-catchup-v1"
CADENCE = "stock-chamber-camera-cadence-v1"
EARLY_READ = "stock-chamber-camera-early-read-v1"
BOOT_VIEWERS = "stock-chamber-camera-boot-viewers-v1"
BOOT_PORTS = "stock-chamber-camera-boot-ports-v1"
TIMING_RETRY = "stock-chamber-camera-timing-retry-v1"
EARLY_GAP_RECOVERY = "stock-chamber-camera-early-gap-recovery-v1"
CLOCK_BASELINE = "stock-chamber-camera-clock-baseline-v1"
HYBRID = "stock-chamber-camera-hybrid-v1"
SAVE_CONFIG = "stock-chamber-camera-save-config-v1"
QUEUE_DIAGNOSTICS = "stock-chamber-camera-queue-diagnostics-v1"
MAPPED_USB = "stock-chamber-camera-mapped-usb-v1"
BOUNDED_QUEUE = "stock-chamber-camera-bounded-queue-v1"
RESTART_RECOVERY = "stock-chamber-camera-restart-recovery-v1"
SINGLE_PAYLOAD = "stock-chamber-camera-single-payload-v1"
VIEWER_RECOVERY = "stock-chamber-camera-viewer-recovery-v1"
STOCK_REPAIR = "stock-chamber-camera-stock-repair-v1"
REBIND_LISTENERS = "stock-chamber-camera-rebind-listeners-v1"
ALL_IDS = [FIRST, RECOVERY, ARM, TIMING, BOUNDARY, QUEUE, BOOT, PROCESS_SCAN,
           WEBRTC, CATCHUP, CADENCE, EARLY_READ, BOOT_VIEWERS, BOOT_PORTS, TIMING_RETRY,
           EARLY_GAP_RECOVERY, CLOCK_BASELINE, HYBRID, SAVE_CONFIG, QUEUE_DIAGNOSTICS,
           MAPPED_USB, BOUNDED_QUEUE, RESTART_RECOVERY, SINGLE_PAYLOAD, VIEWER_RECOVERY,
           STOCK_REPAIR, REBIND_LISTENERS]


@unittest.skipUnless(Path(BASH).is_file(), "bash required")
class CameraMigration(unittest.TestCase):
    def run_case(self, command, **values):
        script = r'''
set -eu
. "$INSTALLER_DIR/installer/detect/features.sh"
. "$INSTALLER_DIR/installer/migrations/catalog.sh"
# Isolate the shared Klippy restart marker left by other installer tests.
sed 's|/tmp/k2-klippy-code-restart-required|$MIGRATION_STATE_DIR/restart-marker|g' \
    "$INSTALLER_DIR/installer/menus/update.sh" > "$MIGRATION_STATE_DIR/update.sh"
. "$MIGRATION_STATE_DIR/update.sh"
# Keep only the real camera row so no other component probes touch the host.
migration_catalog | awk -F'|' '$2=="stock-chamber-camera"' > "$MIGRATION_STATE_DIR/row"
migration_catalog() { cat "$MIGRATION_STATE_DIR/row"; }
migration_require_idle() { return 0; }
warn() { echo "$*" >&2; }
info() { echo "$*"; }
is_cartographer() { test "$CARTO" = 1; }
# Exercise the real dispatcher with an incompatible python3 first on PATH.
unset K2_PYTHON
python3() { echo "unexpected PATH interpreter" >&2; exit 12; }
function /usr/bin/python3 {
    test "$1" = -B && test "$2" = "$INSTALLER_DIR/installer/extras/stock-chamber-camera/manage.py" || exit 13
    shift 2
    case "$1" in
        install|diagnostics|remove) echo "stock $1" ;;
        eligible) test "$INSTALLED" = 1 && test "$COMPATIBLE" = 1 ;;
        current) test "$CURRENT" = 1 ;;
        update)
            echo refresh
            test "$FAIL" = 0 || return 1
            CURRENT="$VERIFY"
            ;;
        *) return 1 ;;
    esac
}
sh() { echo "unexpected restart"; exit 12; }
migration_restart_moonraker() { echo "unexpected restart"; exit 12; }
echo stock-chamber-camera > "$MIGRATION_INSTALLED_SNAPSHOT"
echo stock-chamber-camera > "$MIGRATION_STATE_DIR/plan"
''' + command
        env = dict(os.environ, INSTALLER_DIR=ROOT.as_posix(), K2_PRINTER_MODEL="F008",
                   CARTO="0", INSTALLED="1", COMPATIBLE="1", CURRENT="0",
                   FAIL="0", VERIFY="1")
        env.update(values)
        with tempfile.TemporaryDirectory() as tmp:
            env["MIGRATION_STATE_DIR"] = Path(tmp).as_posix()
            run = subprocess.run([BASH, "-c", script], cwd=ROOT, env=env,
                                 capture_output=True, text=True, timeout=20)
            self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
            self.assertNotIn("unexpected restart", run.stdout)
            return run.stdout

    def test_camera_menu_uses_firmware_python_and_respects_explicit_override(self):
        out = self.run_case(r'''
chamber_camera_action diagnostics
chamber_camera_action install
chamber_camera_action remove
fixture_python() { echo "override $3"; }
K2_PYTHON=fixture_python chamber_camera_action diagnostics
''')
        self.assertEqual(out.splitlines(), [
            "stock diagnostics", "stock install", "stock remove", "override diagnostics"
        ])

    def test_fresh_pro_incompatible_and_removed_are_never_auto_installed(self):
        for options in (dict(INSTALLED="0"),dict(COMPATIBLE="0"),
                        dict(K2_PRINTER_MODEL="F012"),dict(K2_PRINTER_MODEL="")):
            with self.subTest(options=options):
                out = self.run_case(r'''
test -z "$(migration_pending_components)"
if migration_repair_component stock-chamber-camera; then exit 8; fi
test ! -f "$MIGRATION_COMPLETED"
''', **options)
                self.assertNotIn("refresh",out)

    def test_fresh_opt_in_records_only_after_verification(self):
        out = self.run_case(r'''
if migration_mark_component_current stock-chamber-camera; then exit 8; fi
test ! -f "$MIGRATION_COMPLETED"
CURRENT=1
migration_mark_component_current stock-chamber-camera
migration_mark_component_current stock-chamber-camera
cat "$MIGRATION_COMPLETED"
test -z "$(migration_pending_components)"
''')
        self.assertEqual(out.splitlines(), ALL_IDS)

    def test_existing_install_retry_and_completed_migration(self):
        for carto, previous in product(("0", "1"), ALL_IDS[ALL_IDS.index(BOOT):-1]):
            with self.subTest(carto=carto, previous=previous):
                split = ALL_IDS.index(previous) + 1
                out = self.run_case(r'''
printf '%s\n' "$RECEIPTS" > "$MIGRATION_COMPLETED"
test "$(migration_pending_entries | cut -d'|' -f1)" = "$EXPECTED"
test "$(migration_pending_components)" = stock-chamber-camera
FAIL=1
if migration_apply_components "$MIGRATION_STATE_DIR/plan"; then exit 8; fi
test "$(migration_pending_components)" = stock-chamber-camera
FAIL=0
VERIFY=0
if migration_apply_components "$MIGRATION_STATE_DIR/plan"; then exit 9; fi
test "$(migration_pending_components)" = stock-chamber-camera
VERIFY=1
migration_apply_components "$MIGRATION_STATE_DIR/plan"
test -z "$(migration_pending_components)"
cat "$MIGRATION_COMPLETED"
''', CARTO=carto, RECEIPTS="\n".join(ALL_IDS[:split]),
                     EXPECTED="\n".join(ALL_IDS[split:]))
                self.assertIn("\n".join(ALL_IDS), out)
                for migration in ALL_IDS:
                    self.assertEqual(out.count(migration), 1)
                self.assertEqual(out.count("refresh"),3)

    def test_already_completed_skips_hardware_checks(self):
        out = self.run_case(r'''
printf '%s\n' "$RECEIPTS" > "$MIGRATION_COMPLETED"
chamber_camera_action() { touch "$MIGRATION_STATE_DIR/probed"; return 0; }
test -z "$(migration_pending_components)"
test ! -e "$MIGRATION_STATE_DIR/probed"
''', RECEIPTS="\n".join(ALL_IDS))
        self.assertFalse(out.strip())


if __name__ == "__main__":
    unittest.main()
