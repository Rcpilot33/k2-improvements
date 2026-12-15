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
ALL_IDS = [FIRST, RECOVERY, ARM, TIMING, BOUNDARY, QUEUE, BOOT, PROCESS_SCAN,
           WEBRTC, CATCHUP, CADENCE, EARLY_READ, BOOT_VIEWERS, BOOT_PORTS]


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
chamber_camera_action() {
    case "$1" in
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
        versions = ("boot", "scan", "webrtc", "catchup", "cadence", "early-read", "boot-viewers")
        for carto, previous in product(("0", "1"), versions):
            with self.subTest(carto=carto, previous=previous):
                out = self.run_case(r'''
echo stock-chamber-camera-continuous-v1 > "$MIGRATION_COMPLETED"
echo stock-chamber-camera-recovery-v1 >> "$MIGRATION_COMPLETED"
echo stock-chamber-camera-arm-stat-v1 >> "$MIGRATION_COMPLETED"
echo stock-chamber-camera-timing-v1 >> "$MIGRATION_COMPLETED"
echo stock-chamber-camera-boundary-v1 >> "$MIGRATION_COMPLETED"
echo stock-chamber-camera-queue-v1 >> "$MIGRATION_COMPLETED"
echo stock-chamber-camera-boot-v1 >> "$MIGRATION_COMPLETED"
if test "$PREVIOUS" != boot; then
    echo stock-chamber-camera-process-scan-v1 >> "$MIGRATION_COMPLETED"
fi
if test "$PREVIOUS" != boot && test "$PREVIOUS" != scan; then
    echo stock-chamber-camera-webrtc-start-v1 >> "$MIGRATION_COMPLETED"
fi
if test "$PREVIOUS" = catchup || test "$PREVIOUS" = cadence || test "$PREVIOUS" = early-read || test "$PREVIOUS" = boot-viewers; then
    echo stock-chamber-camera-catchup-v1 >> "$MIGRATION_COMPLETED"
fi
if test "$PREVIOUS" = cadence || test "$PREVIOUS" = early-read || test "$PREVIOUS" = boot-viewers; then
    echo stock-chamber-camera-cadence-v1 >> "$MIGRATION_COMPLETED"
fi
if test "$PREVIOUS" = early-read || test "$PREVIOUS" = boot-viewers; then
    echo stock-chamber-camera-early-read-v1 >> "$MIGRATION_COMPLETED"
fi
if test "$PREVIOUS" = boot-viewers; then
    echo stock-chamber-camera-boot-viewers-v1 >> "$MIGRATION_COMPLETED"
    test "$(migration_pending_entries | cut -d'|' -f1)" = stock-chamber-camera-boot-ports-v1
fi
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
''', CARTO=carto, PREVIOUS=previous)
                self.assertIn("\n".join(ALL_IDS), out)
                for migration in ALL_IDS:
                    self.assertEqual(out.count(migration), 1)
                self.assertEqual(out.count("refresh"),3)

    def test_already_completed_skips_hardware_checks(self):
        out = self.run_case(r'''
echo stock-chamber-camera-continuous-v1 > "$MIGRATION_COMPLETED"
echo stock-chamber-camera-recovery-v1 >> "$MIGRATION_COMPLETED"
echo stock-chamber-camera-arm-stat-v1 >> "$MIGRATION_COMPLETED"
echo stock-chamber-camera-timing-v1 >> "$MIGRATION_COMPLETED"
echo stock-chamber-camera-boundary-v1 >> "$MIGRATION_COMPLETED"
echo stock-chamber-camera-queue-v1 >> "$MIGRATION_COMPLETED"
echo stock-chamber-camera-boot-v1 >> "$MIGRATION_COMPLETED"
echo stock-chamber-camera-process-scan-v1 >> "$MIGRATION_COMPLETED"
echo stock-chamber-camera-webrtc-start-v1 >> "$MIGRATION_COMPLETED"
echo stock-chamber-camera-catchup-v1 >> "$MIGRATION_COMPLETED"
echo stock-chamber-camera-cadence-v1 >> "$MIGRATION_COMPLETED"
echo stock-chamber-camera-early-read-v1 >> "$MIGRATION_COMPLETED"
echo stock-chamber-camera-boot-viewers-v1 >> "$MIGRATION_COMPLETED"
echo stock-chamber-camera-boot-ports-v1 >> "$MIGRATION_COMPLETED"
chamber_camera_action() { touch "$MIGRATION_STATE_DIR/probed"; return 0; }
test -z "$(migration_pending_components)"
test ! -e "$MIGRATION_STATE_DIR/probed"
''')
        self.assertFalse(out.strip())


if __name__ == "__main__":
    unittest.main()
