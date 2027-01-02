"""Exercise batch orchestration without touching a printer."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
BASH = shutil.which("bash") or "C:/Program Files/Git/bin/bash.exe"


@unittest.skipUnless(Path(BASH).is_file(), "bash required")
class ExtrasBatchTests(unittest.TestCase):
    def run_batch(self, selection, **options):
        script = r'''
. "$INSTALLER_DIR/installer/menus/extras.sh"
. "$INSTALLER_DIR/installer/detect/printer_fw.sh"
detect_installed_firmware() { echo "${FW:-1.1.8.3}"; }
get_sn_mac.sh() {
    case "$1" in
        board) echo "${BOARD:-CR0CN200400C10}" ;;
        structure_version) echo "${STRUCTURE:-0}" ;;
    esac
    test "$1" != "${FAILED_QUERY:-}"
}
ui_heading() { :; }
info() { echo "INFO:$*"; }
warn() { echo "WARN:$*"; }
press_enter() { :; }
confirm() { test "${DECLINE:-0}" = 0; }
read_prompt() { read -r "$1"; }
is_cartographer() { test "${CARTO:-0}" = 1; }
has_cartographer_configuration() { is_cartographer; }
is_stock_probe() { test "${CARTO:-0}" = 0; }
is_macros() { return 0; }
is_stock_nozzle_camera_available() { test "${K2_PRINTER_MODEL:-}" != F021; }
check_3do_camera_installable() { test "${CAMERA_3DO:-0}" = 1; }
migration_require_idle() { test "${BUSY:-0}" = 0; }
migration_mark_component_current() { echo "MARK:$1"; }
extras_batch_install() {
    echo "INSTALL:$1:defer=$K2_DEFER_FIRMWARE_RESTART:plates=$K2_PLATE_SLICERS"
    test "$1" != "${FAIL:-}"
}
sh() { echo "RESTART:$1:defer=$K2_DEFER_FIRMWARE_RESTART"; test "${RESTART_FAIL:-0}" = 0; }
run_extras_batch
result=$?
echo "OUTER_DEFER:${K2_DEFER_FIRMWARE_RESTART:-unset}"
exit "$result"
'''
        result = subprocess.run([BASH, "-c", script], input=selection.encode(),
                              capture_output=True, timeout=15,
                              env=dict(os.environ, INSTALLER_DIR=ROOT.as_posix(),
                                       **options))
        result.stdout = result.stdout.decode()
        result.stderr = result.stderr.decode()
        return result

    def test_standard_skips_unsupported_hardware(self):
        result = self.run_batch("1\n", K2_PRINTER_MODEL="F021")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("INSTALL:kamp-adaptive-purge:", result.stdout)
        self.assertNotIn("r3men-bed", result.stdout)
        self.assertNotIn("nozzle-camera", result.stdout)

    def test_3do_camera_can_be_selected_when_present(self):
        result = self.run_batch("7\n", CAMERA_3DO="1")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("INSTALL:3do-camera:defer=1", result.stdout)
        self.assertNotIn("INSTALL:3do-camera:", self.run_batch("7\n").stdout)

    def test_adaptive_extra_is_last_and_only_for_stock(self):
        for choice, camera in (("7", "0"), ("8", "1")):
            result = self.run_batch(choice + "\n", CAMERA_3DO=camera)
            self.assertIn("INSTALL:prtouch-adaptive-mesh:defer=1", result.stdout)
            self.assertIn("MARK:prtouch-adaptive-mesh", result.stdout)
        self.assertNotIn("prtouch-adaptive-mesh", self.run_batch("7\n", CARTO="1").stdout)

    def test_standard_adaptive_only_on_verified_stock_profile(self):
        result = self.run_batch("5\n", K2_PRINTER_MODEL="F021")
        self.assertIn("5. prtouch-adaptive-mesh (EXPERIMENTAL)", result.stdout)
        self.assertIn("INSTALL:prtouch-adaptive-mesh:defer=1", result.stdout)
        self.assertIn("MARK:prtouch-adaptive-mesh", result.stdout)
        for case in (dict(CARTO="1"), dict(FW="1.1.5.5"), dict(BOARD="other"),
                     dict(STRUCTURE="1"), dict(FAILED_QUERY="board"),
                     dict(FAILED_QUERY="structure_version")):
            result = self.run_batch("0\n", K2_PRINTER_MODEL="F021", **case)
            self.assertNotIn("prtouch-adaptive-mesh", result.stdout)

    def test_camera_installer_only_skips_device_probe_for_managed_controls(self):
        installer = "installer/extras/3do-camera/install.sh"
        script = r'''
set -eu
export PRINTER_CFG_DIR="$FIXTURE/config" KLIPPER_DIR="$FIXTURE/no-klipper" K2_PYTHON=probe
mkdir -p "$PRINTER_CFG_DIR/custom"
config="$PRINTER_CFG_DIR/custom/nozzle_camera_3do.cfg"
case "$1" in
    managed) ln -s "$(dirname "$(readlink -f "$0")")/nozzle_camera_3do.cfg" "$config" ;;
    foreign) touch "$FIXTURE/other.cfg"; ln -s "$FIXTURE/other.cfg" "$config" ;;
esac
v4l2-ctl() { :; }
probe() { echo "USB probe: $3" >&2; return 1; }
. "$0"
'''
        for state in ("fresh", "foreign", "managed"):
            with self.subTest(state=state), tempfile.TemporaryDirectory() as temp:
                env = dict(os.environ, FIXTURE=Path(temp).as_posix())
                if os.name == "nt":
                    env["MSYS"] = "winsymlinks:sysfile"
                result = subprocess.run([BASH, "-c", script, installer, state], cwd=ROOT,
                                        capture_output=True, text=True, env=env, timeout=15)
                # Stop at the missing Klipper fixture before any system files are touched.
                expected = "Klipper setup missing" if state == "managed" else "USB probe: device"
                self.assertEqual(result.stderr.strip(), expected)
                self.assertNotEqual(result.returncode, 0)

    def test_order_deduplication_and_single_restart(self):
        result = self.run_batch("6 3 6\n")
        self.assertEqual(result.returncode, 0, result.stderr)
        out = result.stdout
        self.assertEqual(out.count("INSTALL:"), 2)
        self.assertNotIn("R3MEN is only", out)
        self.assertLess(out.index("INSTALL:kamp"), out.index("INSTALL:material"))
        self.assertEqual(out.count("RESTART:"), 1)
        self.assertIn("defer=1", out)
        self.assertIn("klippy_code_restart.sh:defer=0", out)
        self.assertLess(out.index("RESTART:"), out.index("MARK:"))
        self.assertIn("OUTER_DEFER:unset", out)

    def test_invalid_cancel_busy_and_declined_do_not_mutate(self):
        for selection, options in (("999\n", {}), ("1 bad\n", {}),
                                   ("\n", {}), ("0\n", {}), ("   \n", {}),
                                   ("3\n", {"BUSY": "1"}),
                                   ("3\n", {"DECLINE": "1"})):
            with self.subTest(selection=selection, options=options):
                out = self.run_batch(selection, **options).stdout
                self.assertNotIn("INSTALL:", out)
                self.assertNotIn("RESTART:", out)

    def test_failure_stops_remaining_and_restarts_partial_install(self):
        result = self.run_batch("3 5 6\n", FAIL="global-prtouch-offsets")
        self.assertNotEqual(result.returncode, 0)
        self.assertNotIn("INSTALL:material", result.stdout)
        self.assertEqual(result.stdout.count("RESTART:"), 1)
        self.assertIn("MARK:kamp-adaptive-purge", result.stdout)
        self.assertNotIn("MARK:global-prtouch-offsets", result.stdout)

    def test_failed_restart_marks_nothing_current(self):
        result = self.run_batch("3\n", RESTART_FAIL="1")
        self.assertNotEqual(result.returncode, 0)
        self.assertNotIn("MARK:", result.stdout)

    def test_r3men_notice_when_selected(self):
        result = self.run_batch("1\n")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("R3MEN is only", result.stdout)

    def test_plate_workflow_for_each_probe_type(self):
        for carto, name in (("0", "plate-aware-mesh"),
                            ("1", "cartographer-plate-workflow")):
            result = self.run_batch("4 5\n3\n", CARTO=carto)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("INSTALL:%s:defer=1:plates=both" % name, result.stdout)
            self.assertNotIn("INSTALL:secure-auth", result.stdout)


if __name__ == "__main__":
    unittest.main()
