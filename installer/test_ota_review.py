"""Exercise the local OTA review without connecting to a printer."""
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile


ROOT = Path(__file__).resolve().parents[1]
BASH = shutil.which("bash") or "C:/Program Files/Git/bin/bash.exe"
SPEC = importlib.util.spec_from_file_location("verify_ota_runtime",
                                              ROOT / "installer/migrations/verify_ota_runtime.py")
runtime = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(runtime)


class RuntimeTests(unittest.TestCase):
    def test_adaptive_upgrade_requires_active_probe_scanner_and_mode(self):
        status = {"probe": {}, "k2_prtouch_mesh": {"mode": "SAVED"}}
        commands = {"PR_TOUCH_MESH_MODE", "PR_TOUCH_MESH_TOGGLE"}
        def request(path):
            if path == "/printer/gcode/help":
                return commands
            return {"status": status}
        with self.assertRaisesRegex(ValueError, "scanner"):
            runtime.verify_prtouch_mesh(request)
        status["prime_tower"] = {}
        with self.assertRaisesRegex(ValueError, "grid handler"):
            runtime.verify_prtouch_mesh(request)
        status["k2_prtouch_mesh"]["grid_version"] = 2
        with self.assertRaisesRegex(ValueError, "grid handler"):
            runtime.verify_prtouch_mesh(request)
        status["k2_prtouch_mesh"]["grid_version"] = 3
        with self.assertRaisesRegex(ValueError, "PR_TOUCH_MESH_STATUS"):
            runtime.verify_prtouch_mesh(request)
        commands.update(("PR_TOUCH_MESH_ADAPTIVE", "PR_TOUCH_MESH_SAVED", "PR_TOUCH_MESH_STATUS"))
        runtime.verify_prtouch_mesh(request)
        status["k2_prtouch_mesh"]["mode"] = "ADAPTIVE"
        runtime.verify_prtouch_mesh(request)
        del status["k2_prtouch_mesh"]
        with self.assertRaisesRegex(ValueError, "PR Touch"):
            runtime.verify_prtouch_mesh(request)

    def test_standard_runtime_requires_fan_macro_without_bed_assist(self):
        api = {"/printer/info": {"state": "ready"},
               "/printer/gcode/help": dict.fromkeys(("start_print", "m191")),
               "/machine/update/status?refresh=false": {"version_info": {"fluidd": {}}}}
        with patch.dict(os.environ, K2_PRINTER_MODEL="F021"):
            runtime.verify("stock-probe", request=api.__getitem__)
            del api["/printer/gcode/help"]["m191"]
            with self.assertRaisesRegex(ValueError, "M191"):
                runtime.verify("stock-probe", request=api.__getitem__)

    def test_only_accepts_registered_macros_and_updaters_for_selected_setup(self):
        api = {"/printer/info": {"state": "ready"},
               "/printer/gcode/help": dict.fromkeys(("start_print", "bed_assist")),
               "/machine/update/status?refresh=false": {"version_info": {"fluidd": {}}}}
        runtime.verify("stock-probe", request=api.__getitem__)
        with self.assertRaisesRegex(ValueError, "MATERIAL_Z_OFFSETS"):
            runtime.verify("stock-probe", ["material-z-offsets"], api.__getitem__)
        with self.assertRaisesRegex(ValueError, "A63_CARTO_INFO"):
            runtime.verify("cartographer", request=api.__getitem__)
        api["/printer/gcode/help"].update(dict.fromkeys(("A63_CARTO_INFO", "A62_CARTO_LIST_MODELS")))
        with self.assertRaisesRegex(ValueError, "missing Moonraker updaters: cartographer"):
            runtime.verify("cartographer", request=api.__getitem__)
        api["/machine/update/status?refresh=false"]["version_info"]["cartographer"] = {}
        status = {"k2_cartographer_touchscreen": {}, "probe": {"z_offset": None}}
        api["/printer/objects/query?k2_cartographer_touchscreen=installed&probe=z_offset"] = {"status": status}
        with self.assertRaisesRegex(ValueError, "touchscreen"):
            runtime.verify("cartographer", request=api.__getitem__)
        status["k2_cartographer_touchscreen"]["installed"] = True
        status["probe"]["z_offset"] = 0.0
        compat = {}
        api["/printer/objects/query?k2_prtouch_version_compat"] = {
            "status": {"k2_prtouch_version_compat": compat}}
        with self.assertRaisesRegex(ValueError, "print preparation"):
            runtime.verify("cartographer", request=api.__getitem__)
        compat.update(installed=True, reported=True, config_reported=True,
                      object_registered=True, native_section=False, driver_loaded=False)
        for key, value in list(compat.items()):
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, "print preparation"):
                compat[key] = not value
                runtime.verify("cartographer", request=api.__getitem__)
            compat[key] = value
        for model in ("F008", "F012", "F021"):
            with self.subTest(model=model), patch.dict(os.environ, K2_PRINTER_MODEL=model):
                commands = api["/printer/gcode/help"].copy()
                if model == "F021":
                    del commands["bed_assist"]
                    commands["m191"] = None
                with patch.dict(api, {"/printer/gcode/help": commands}):
                    runtime.verify("cartographer", request=api.__getitem__)
        api["/printer/info"]["state"] = "error"
        with self.assertRaisesRegex(ValueError, "Ready"):
            runtime.verify("stock-probe", request=api.__getitem__)


@unittest.skipUnless(Path(BASH).is_file(), "requires Bash")
class ReviewTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.state = Path(directory.name)
        self.snapshot = self.state / "verified-setup"
        self.snapshot.write_text("firmware=1.1.5.5\nmodel=K2 Plus\nsetup=stock-probe\noption=kamp-adaptive-purge\n")

    def shell(self, script, stdin="", **env):
        setup = """
set -u
. installer/lib/common.sh
. installer/detect/printer_fw.sh
. installer/menus/update.sh
. installer/menus/ota_review.sh
detect_installed_firmware() { echo "$FW"; }
get_sn_mac.sh() {
    case "$1" in
        board) echo "$BOARD"; return "${BOARD_STATUS:-0}" ;;
        structure_version) echo "$STRUCTURE"; return "${STRUCTURE_STATUS:-0}" ;;
        *) return 1 ;;
    esac
}
ota_bootstrap_check() { return 0; }
has_cartographer_configuration() { return 1; }
is_start_print_fast_stop_eligible() { return 1; }
ota_component_ready() { return 0; }
python3() { return "$RUNTIME_STATUS"; }
"""
        environment = dict(os.environ, MIGRATION_STATE_DIR=self.state.as_posix(),
                           FW="1.1.8.0", K2_PRINTER_MODEL="F008", RUNTIME_STATUS="0",
                           BOARD="CR0CN200400C10", STRUCTURE="0")
        environment.update(env)
        result = subprocess.run([BASH, "-c", setup + script], cwd=ROOT, env=environment,
                                input=stdin.encode(), capture_output=True, timeout=15)
        result.stdout = result.stdout.decode()
        result.stderr = result.stderr.decode()
        return result

    def test_ota_macro_repair_keeps_saved_fan_speed_on_retry(self):
        overrides = self.state / "overrides.cfg"
        overrides.write_text("[gcode_macro _M191_VARS]\nvariable_circulation_fan_speed: 25.0\ngcode:\n")
        script = """
INSTALLER_DIR=$PWD
OTA_REVIEW_ACTIVE=1
sh() {
    test "$1" = "$INSTALLER_DIR/features/macros/install.sh" || return 1
    command python3 -B features/macros/overrides/ensure_m191_settings.py "$MIGRATION_STATE_DIR/overrides.cfg"
}
migration_repair_component macros
"""
        for _ in range(2):
            result = self.shell(script)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("variable_circulation_fan_speed: 25.0\n", overrides.read_text())
            self.assertEqual(overrides.read_text().count("variable_circulation_fan_high_speed:"), 1)

    def test_ota_bridge_only_for_installed_plus_cartographer_with_dual_launcher(self):
        custom = self.state / "config/custom"
        custom.mkdir(parents=True)
        (custom / "cartographer.cfg").write_text("serial: /dev/cartographer\n")
        harness = """
PRINTER_CFG_DIR="$MIGRATION_STATE_DIR/config"
INSTALLER_DIR=$PWD
readlink() { echo "$ROUTE"; }
ota_scan "$SETUP" ""
"""
        route = "/mnt/UDISK/bin/k2-kernel-dual-p6"
        self.assertEqual(self.shell(harness, SETUP="cartographer", ROUTE=route, FW="1.1.9.9").stdout,
                         "cartographer-bridge\n")
        for model, setup, link, expected in [
                ("F008", "cartographer", route, "cartographer-bridge\n"),
                ("F008", "stock-probe", route, ""), ("F012", "cartographer", route, ""),
                ("F008", "cartographer", "/other/bridge", "")]:
            result = self.shell(harness, K2_PRINTER_MODEL=model, SETUP=setup, ROUTE=link)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout, expected)
        repair = """
K2_PYTHON=bridge
bridge() { echo "called $4"; return "$FAIL"; }
OTA_REVIEW_ACTIVE=1
K2_OTA_ACTIVITY_CONFIRM=1 migration_repair_component cartographer-bridge
"""
        pending = self.state / "ota-bridge-pending"
        first = self.shell(harness + repair, SETUP="cartographer", ROUTE=route, FAIL="1")
        self.assertNotEqual(first.returncode, 0)
        self.assertTrue(pending.exists())
        stock = "/mnt/UDISK/root/k2-improvements/features/cartographer/usb_bridge_new"
        retry = self.shell(harness + repair, SETUP="cartographer", ROUTE=stock, FAIL="0")
        self.assertEqual(retry.returncode, 0, retry.stderr)
        self.assertIn("called ota-bridge", retry.stdout)
        self.assertFalse(pending.exists())
        self.assertEqual(self.shell(harness, SETUP="cartographer", ROUTE=stock).stdout, "")
        (custom / "cartographer.cfg").write_text("serial: /dev/ttyS1\n")
        result = self.shell(harness, SETUP="cartographer", ROUTE=route)
        self.assertEqual(result.stdout, "")

    def test_restart_preference_and_hook_review_for_both_probes(self):
        custom = self.state / "config/custom"
        custom.mkdir(parents=True)
        (custom / "overrides.cfg").write_text("# custom\n")
        flag = self.state / "clear-page-cache-after-restart"
        harness = """
INSTALLER_DIR=$PWD
. installer/detect/features.sh
PRINTER_CFG_DIR="$MIGRATION_STATE_DIR/config"
python3() { "$TEST_PYTHON" "$@"; }
ota_component_ready() { [ "$1" != memory-management ]; }
"""

        def run(command, answers="", **env):
            return self.shell(harness + command, answers, TEST_PYTHON=Path(sys.executable).as_posix(), **env)

        for setup in ("stock-probe", "cartographer"):
            capture = f'ota_write_snapshot "$FW" {setup} "" captured'
            check = f"ota_settings check {setup}"
            restore = f"ota_settings restore {setup}"
            scan = f'ota_scan {setup} ""'
            self.assertEqual(run(scan).stdout, "")
            self.assertEqual(run(capture).returncode, 0)
            self.assertIn("restart_clear=off", self.snapshot.read_text())
            flag.mkdir()
            self.assertEqual(run(check).returncode, 3)
            self.assertEqual(run(restore, "k\n").returncode, 0)
            self.assertTrue(flag.is_dir())
            self.assertEqual(run(restore, "y\n").returncode, 0)
            self.assertFalse(flag.exists())
            flag.mkdir()
            self.assertEqual(run(capture).returncode, 0)
            self.assertIn("restart_clear=on", self.snapshot.read_text())
            flag.rmdir()
            self.assertEqual(run(check).returncode, 3)
            self.assertEqual(run(restore, "\n").returncode, 1)
            for env in (dict(FW="1.1.8.2"), dict(K2_PRINTER_MODEL="F012")):
                self.assertEqual(run(restore, "y\n", **env).returncode, 0)
                self.assertFalse(flag.exists())
            self.assertEqual(run(restore, "y\n").returncode, 0)
            self.assertTrue(flag.is_dir())
            self.assertEqual(run(scan).stdout, "memory-management\n")
            self.assertEqual(run(scan, FW="1.1.8.2").stdout, "")
            self.assertEqual(run(check).returncode, 0)
            self.assertEqual(run(capture, FW="1.1.7.0").returncode, 0)
            self.assertNotIn("restart_clear=", self.snapshot.read_text())
            self.assertEqual(run(check).returncode, 0)
            self.assertTrue(flag.is_dir())
            flag.rmdir()

    def test_retry_only_advances_snapshot_after_success(self):
        original = self.snapshot.read_bytes()
        for settings in ({"RUNTIME_STATUS": "1"}, {"FW": ""}):
            with self.subTest(settings=settings):
                result = self.shell("ota_review", **settings)
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(self.snapshot.read_bytes(), original)
        result = self.shell("ota_review")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("firmware=1.1.8.0", self.snapshot.read_text())
        self.assertIn("option=kamp-adaptive-purge", self.snapshot.read_text())

    def test_firmware_advisory_is_informational_and_model_specific(self):
        for model, version, expected in (
            ("F008", "1.1.3.13", ""), ("F008", "1.1.8.0", ""),
            ("F008", "1.1.8.0.1", "untested"), ("F008", "1.1.8.9", "untested"),
            ("F012", "1.1.8.3", ""), ("F012", "1.1.5.5", ""),
            ("F012", "1.1.8.16", "reviewed offline"), ("F021", "1.1.8.9", "reviewed offline"),
            ("F021", "1.1.8.3", ""), ("F021", "1.1.5.5", "untested"), ("F021", "", "unknown"),
        ):
            with self.subTest(model=model, version=version):
                result = self.shell('firmware_advisory "$K2_PRINTER_MODEL" "$FW"',
                                    K2_PRINTER_MODEL=model, FW=version)
                self.assertEqual(result.returncode, 0, result.stderr)
                if expected:
                    self.assertIn(expected, result.stderr)
                else:
                    self.assertEqual(result.stdout, "")
                    self.assertEqual(result.stderr, "")

    def test_standard_1183_setup_has_no_firmware_label(self):
        script = """
. installer/menus/install_all.sh
. installer/menus/install_no_carto.sh
clear() { :; }
_INSTALL_ALL_ORDER=
_INSTALL_NO_CARTO_ORDER=
"$ACTION" 2>&1
"""
        for action in ("menu_install_no_carto", "menu_install_all"):
            with self.subTest(action=action):
                result = self.shell(script, "n\n", K2_PRINTER_MODEL="F021", ACTION=action, FW="1.1.8.3")
                self.assertIn("Proceed with", result.stdout)
                self.assertNotRegex(result.stdout + result.stderr, r"(?i)\b(untested|validated)\b")

    def test_fresh_setup_warns_before_the_existing_confirmation(self):
        script = """
. installer/menus/install_all.sh
. installer/menus/install_no_carto.sh
clear() { :; }
_INSTALL_ALL_ORDER=
_INSTALL_NO_CARTO_ORDER=
migration_require_idle() { echo reached-idle-check; return 1; }
"$ACTION" 2>&1
"""
        for model in ("F008", "F012", "F021"):
            for action in ("menu_install_no_carto", "menu_install_all"):
                for answer in ("n", "y"):
                    with self.subTest(model=model, action=action, answer=answer):
                        result = self.shell(script, answer + "\n", K2_PRINTER_MODEL=model,
                                            ACTION=action, FW="1.1.9.0")
                        self.assertIn(f"Firmware 1.1.9.0 is untested on {model}", result.stdout)
                        self.assertLess(result.stdout.index("untested"), result.stdout.index("Proceed with"))
                        self.assertEqual(result.stdout.count("[y/N]"), 1)
                        self.assertEqual("reached-idle-check" in result.stdout, answer == "y")

    def test_fresh_setup_on_unlisted_firmware_records_only_selected_setup(self):
        for model in ("F008", "F012", "F021"):
            for setup in ("stock-probe", "cartographer"):
                with self.subTest(model=model, setup=setup):
                    self.snapshot.unlink(missing_ok=True)
                    result = self.shell("""
ota_detect_options() { :; }
check_firmware_profile "$K2_PRINTER_MODEL" "$FW" && ota_setup_installed "$SETUP"
""", K2_PRINTER_MODEL=model, FW="1.1.9.0", SETUP=setup)
                    self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                    saved = self.snapshot.read_text()
                    self.assertIn("firmware=1.1.9.0", saved)
                    self.assertIn("setup=" + setup, saved)
                    self.assertIn("state=verified", saved)
                    self.assertNotIn("option=", saved)

    def test_unlisted_ota_retry_keeps_settings_and_completed_migrations(self):
        completed = self.state / "completed-migrations"
        completed.write_text("k2-plus-memory-restart-only-v8\n")
        pending = self.state / "settings-restart-pending"
        script = """
has_cartographer_configuration() { return 0; }
extra_line() { :; }
ota_component_ready() {
    case "$1" in
        better-init|macros|global-prtouch-offsets|3do-camera)
            [ -f "$MIGRATION_STATE_DIR/repaired" ] ;;
        *) return 0 ;;
    esac
}
migration_apply_components() {
    cat "$1" >> "$MIGRATION_STATE_DIR/repaired"
    rm -f "$MIGRATION_STATE_DIR/settings-restart-pending"
}
ota_review
"""
        original = ("firmware=1.1.8.0\nmodel=K2 Plus\nsetup=cartographer\n"
                    "option=kamp-adaptive-purge\noption=global-prtouch-offsets\n")
        self.snapshot.write_text(original)
        archive = self.state / "settings-cartographer.zip"
        archive.write_bytes(b"saved settings")
        pending.touch()
        repaired = self.state / "repaired"
        for answer in ("\n", "n\n"):
            result = self.shell(script, answer, FW="1.1.8.2")
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("These repairs modify files supplied by Creality for firmware 1.1.8.2", result.stdout)
            self.assertTrue(pending.exists())
            self.assertFalse(repaired.exists())
            self.assertEqual(self.snapshot.read_text(), original)
        for answer in ("y\n", ""):
            result = self.shell(script, answer, FW="1.1.8.2")
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertEqual(repaired.read_text().splitlines(), ["better-init", "macros"])
            self.assertFalse(pending.exists())
            self.assertEqual(self.snapshot.read_text().splitlines(), [
                "firmware=1.1.8.2", "model=K2 Plus", "setup=cartographer",
                "state=verified", "option=kamp-adaptive-purge"])
            self.assertEqual(archive.read_bytes(), b"saved settings")
            self.assertEqual(completed.read_text(), "k2-plus-memory-restart-only-v8\n")

    def test_core_repairs_allow_unlisted_versions_after_confirmation(self):
        script = """
extra_line() { :; }
ota_component_ready() { [ "$1" != macros ] || [ -f "$MIGRATION_STATE_DIR/repaired" ]; }
migration_apply_components() {
    [ "$(cat "$1")" = macros ] && touch "$MIGRATION_STATE_DIR/repaired"
}
ota_review
"""
        original = self.snapshot.read_bytes()
        repaired = self.state / "repaired"
        for model in ("F008", "F012", "F021"):
            for fw in ("1.1.3.12", "1.1.5.5", "1.1.8.0", "1.1.8.3", "1.1.8.9",
                       "1.1.8.16", "1.1.9.0", "1.1.9.0-beta"):
                with self.subTest(model=model, fw=fw):
                    self.snapshot.write_bytes(original)
                    repaired.unlink(missing_ok=True)
                    result = self.shell(script, "y\n", K2_PRINTER_MODEL=model, FW=fw)
                    self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                    self.assertTrue(repaired.exists())
                    if model == "F021" and fw == "1.1.8.3":
                        self.assertIn("These repairs modify files supplied by Creality", result.stdout)
                        self.assertNotRegex(result.stdout + result.stderr, r"(?i)\b(untested|validated)\b")
                    if fw.startswith("1.1.9.0"):
                        self.assertIn(f"Firmware {fw} is untested on {model}", result.stderr)
                    if fw == "1.1.3.12":
                        self.assertIn("Skipping START_PRINT Fast Stop", result.stdout)
                    self.assertIn("firmware=" + fw + "\n", self.snapshot.read_text())
        for model, answer in (("F008", "n"), ("F012", ""), ("F021", "n"), ("", "y"), ("F099", "y")):
            with self.subTest(model=model, answer=answer):
                self.snapshot.write_bytes(original)
                repaired.unlink(missing_ok=True)
                result = self.shell(script, answer + "\n", K2_PRINTER_MODEL=model, FW="1.1.9.0")
                self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertFalse(repaired.exists())
                self.assertEqual(self.snapshot.read_bytes(), original)

    def test_new_profiles_checked_before_settings_repair_or_restart(self):
        original = self.snapshot.read_bytes()
        archive = self.state / "settings-stock-probe.zip"
        archive.write_bytes(b"saved")
        marker = self.state / "settings-restart-pending"
        marker.touch()
        script = """
ota_settings() { echo unexpected-settings; }
migration_require_idle() { return 0; }
sh() { echo unexpected-restart; }
ota_review
"""
        for fw in ("1.1.8.9", "1.1.8.16"):
            for model in ("F021", "F012"):
                cases = [dict(BOARD=""), dict(BOARD="CR0CN240319C13"), dict(BOARD_STATUS="1")]
                if model == "F021":
                    cases.extend(dict(STRUCTURE=value) for value in ("1", "2", "", "00", "unknown"))
                    cases.append(dict(STRUCTURE_STATUS="1"))
                for fields in cases:
                    with self.subTest(fw=fw, model=model, fields=fields):
                        result = self.shell(script, K2_PRINTER_MODEL=model, FW=fw, **fields)
                        self.assertNotEqual(result.returncode, 0)
                        self.assertNotIn("unexpected-", result.stdout)
                        self.assertEqual(self.snapshot.read_bytes(), original)
                        self.assertTrue(marker.exists())
                        self.assertEqual(archive.read_bytes(), b"saved")
            pro = self.shell('check_firmware_profile F012 "$FW"', FW=fw, STRUCTURE_STATUS="1")
            self.assertEqual(pro.returncode, 0, pro.stderr)

    def test_standard_cartographer_ota_retry_with_completed_migrations(self):
        original = (b"firmware=1.1.8.3\nmodel=K2 Standard\nsetup=cartographer\nstate=captured\n"
                    b"option=kamp-adaptive-purge\noption=nozzle-camera\noption=r3men-bed\n"
                    b"option=nozzle-usb-cartographer\noption=global-prtouch-offsets\n")
        self.snapshot.write_bytes(original)
        marker = self.state / "settings-restart-pending"
        marker.touch()
        archive = self.state / "settings-cartographer.zip"
        archive.write_bytes(b"saved")
        completed = self.state / "completed-migrations"
        catalog = (ROOT / "installer/migrations/catalog.sh").read_text().splitlines()
        installed = {"cartographer", "save-config-restart", "virtual-sdcard-guard"}
        rows = (line.split("|", 2) for line in catalog if "|" in line)
        completed.write_bytes("".join(mid + "\n" for mid, component, _ in rows if component in installed).encode())
        before = completed.read_bytes()
        script = """
INSTALLER_DIR=$PWD
. installer/migrations/catalog.sh
has_cartographer_configuration() { return 0; }
ota_settings() { [ "$1" = check ]; }
ota_component_ready() {
    case "$1" in
        cartographer) [ -f "$MIGRATION_STATE_DIR/ready" ] ;;
        *) return 0 ;;
    esac
}
extra_line() { :; }
confirm() { return 0; }
migration_require_idle() { return 0; }
migration_component_applicable() { return 0; }
migration_component_installed() { ota_component_ready "$1"; }
migration_reconcile_fluidd_layout() { return 0; }
migration_repair_component() { echo "repair $1"; [ "$1" = cartographer ]; }
sh() {
    echo "restart ${1##*/}"
    [ "$RESTART" = ok ] && touch "$MIGRATION_STATE_DIR/ready"
}
ota_review
"""
        env = dict(FW="1.1.9.0", K2_PRINTER_MODEL="F021")
        failed = self.shell(script, RESTART="failed", **env)
        self.assertNotEqual(failed.returncode, 0)
        self.assertIn("final protected restart failed", failed.stderr)
        self.assertEqual(self.snapshot.read_bytes(), original)
        self.assertTrue(marker.exists())
        self.assertEqual(completed.read_bytes(), before)
        result = self.shell(script, RESTART="ok", **env)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("repair cartographer", result.stdout)
        self.assertIn("Skipping nozzle-camera.", result.stderr)
        self.assertIn("Skipping global-prtouch-offsets.", result.stderr)
        self.assertNotIn("Skipping kamp-adaptive-purge", result.stderr)
        self.assertEqual(result.stdout.count("restart klippy_code_restart.sh"), 1)
        self.assertFalse(marker.exists())
        self.assertEqual(self.snapshot.read_text().splitlines(), [
            "firmware=1.1.9.0", "model=K2 Standard", "setup=cartographer",
            "state=verified", "option=kamp-adaptive-purge"])
        again = self.shell(script, RESTART="failed", **env)
        self.assertEqual(again.returncode, 0, again.stderr)
        self.assertNotIn("repair cartographer", again.stdout)
        self.assertEqual(completed.read_bytes(), before)
        self.assertEqual(archive.read_bytes(), b"saved")

    def test_erased_option_stays_in_repair_plan_after_failure(self):
        original = self.snapshot.read_bytes()
        result = self.shell("""
ota_component_ready() { [ "$1" != kamp-adaptive-purge ]; }
extra_line() { :; }
confirm() { return 0; }
migration_apply_components() { cat "$1"; return 1; }
ota_review
""")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Missing or incomplete components:\nkamp-adaptive-purge", result.stdout)
        self.assertEqual(original, self.snapshot.read_bytes())

    def test_review_recovers_saved_factory_camera_with_one_protected_restart(self):
        original = b"firmware=1.1.5.5\nsetup=cartographer\noption=nozzle-camera\n"
        self.snapshot.write_bytes(original)
        script = """
INSTALLER_DIR=$PWD
. installer/menus/extras.sh
has_cartographer_configuration() { return 0; }
is_stock_nozzle_camera_available() { [ "$COMPATIBLE" = yes ]; }
ota_component_ready() { [ "$1" != nozzle-camera ] || [ -f "$MIGRATION_STATE_DIR/stream" ]; }
migration_require_idle() { return 0; }
migration_reconcile_fluidd_layout() { return 0; }
migration_mark_component_current() { return 0; }
sh() {
    case "$1:$K2_DEFER_FIRMWARE_RESTART" in
        */extras/nozzle-camera/install.sh:1) touch "$MIGRATION_STATE_DIR/stream" ;;
        */scripts/klippy_code_restart.sh:0) echo 'camera restart' ;;
        *) return 1 ;;
    esac
}
ota_review
"""
        blocked = self.shell(script, COMPATIBLE="no")
        self.assertNotEqual(blocked.returncode, 0)
        self.assertFalse((self.state / "stream").exists())
        self.assertEqual(self.snapshot.read_bytes(), original)
        repaired = self.shell(script, "y\n", COMPATIBLE="yes")
        self.assertEqual(repaired.returncode, 0, repaired.stdout + repaired.stderr)
        self.assertEqual(repaired.stdout.count("camera restart"), 1)
        self.assertIn("Verified cartographer on firmware 1.1.8.0", repaired.stdout)

    def test_stock_ota_activates_runtime_before_offset_repair(self):
        original = b"firmware=1.1.8.0\nsetup=stock-probe\noption=global-prtouch-offsets\noption=nozzle-camera\n"
        script = """
INSTALLER_DIR=$PWD
extra_line() { :; }
confirm() { return 0; }
ota_component_ready() {
    case "$1" in
        macros|moonraker-service|nozzle-camera|global-prtouch-offsets) test -f "$MIGRATION_STATE_DIR/$1" ;;
        *) return 0 ;;
    esac
}
printer_activity_state() {
    if [ -f "$MIGRATION_STATE_DIR/ready" ]; then echo "$AFTER_RESTART"; else echo unknown; fi
}
press_enter() { :; }
migration_repair_component() {
    echo "install $1"
    if [ "$1" = global-prtouch-offsets ]; then
        [ "$(printer_activity_state)" = standby ] || return 1
    fi
    touch "$MIGRATION_STATE_DIR/$1"
}
migration_reconcile_fluidd_layout() { return 0; }
migration_mark_component_current() { return 0; }
sh() {
    echo "restart"
    touch "$MIGRATION_STATE_DIR/ready"
}
ota_review
"""
        self.snapshot.write_bytes(original)
        busy = self.shell(script, FW="1.1.5.2", AFTER_RESTART="paused")
        self.assertNotEqual(busy.returncode, 0)
        self.assertIn("cannot update or repair components while the printer is paused", busy.stderr)
        self.assertNotIn("install global-prtouch-offsets", busy.stdout)
        self.assertEqual(self.snapshot.read_bytes(), original)
        for name in ("ready", "macros", "moonraker-service", "nozzle-camera"):
            (self.state / name).unlink()
        result = self.shell(script, FW="1.1.5.2", AFTER_RESTART="standby")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        stages = [line for line in result.stdout.splitlines() if line.startswith("install ") or line == "restart"]
        self.assertEqual(stages, ["install moonraker-service", "install macros", "install nozzle-camera",
                                  "restart", "install global-prtouch-offsets", "restart"])
        self.assertIn("firmware=1.1.5.2", self.snapshot.read_text())

    def test_review_repairs_nozzle_protection_after_core_and_resumes_after_back(self):
        original = b"firmware=1.1.6.4\nsetup=cartographer\noption=nozzle-usb-cartographer\n"
        self.snapshot.write_bytes(original)
        script = """
has_cartographer_configuration() { return 0; }
extra_line() { :; }
ota_component_ready() {
    case "$1" in
        cartographer|nozzle-usb-cartographer) test -f "$MIGRATION_STATE_DIR/$1" ;;
        *) return 0 ;;
    esac
}
migration_apply_components() {
    [ "$(cat "$1")" = cartographer ] && touch "$MIGRATION_STATE_DIR/cartographer"
}
sh() {
    [ "$1" = "$INSTALLER_DIR/installer/extras/nozzle-usb-cartographer/install.sh" ] &&
    [ "$2" = --ota-repair ] && [ "$K2_DEFER_FIRMWARE_RESTART" = 0 ] &&
    ota_component_ready cartographer || return 1
    echo 'wiring prompt'
    [ "$CHOICE" = back ] && return 2
    [ "$CHOICE" = failed ] || touch "$MIGRATION_STATE_DIR/nozzle-usb-cartographer"
}
migration_mark_component_current() { echo "record $1"; }
ota_review
"""
        for choice in ("back", "failed"):
            result = self.shell(script, "y\n", CHOICE=choice)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("wiring prompt", result.stdout)
            self.assertNotIn("record nozzle-usb-cartographer", result.stdout)
            self.assertEqual(self.snapshot.read_bytes(), original)
        result = self.shell(script, CHOICE="apply")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("record nozzle-usb-cartographer", result.stdout)
        self.assertIn("Verified cartographer on firmware 1.1.8.0", result.stdout)
        self.assertIn("option=nozzle-usb-cartographer", self.snapshot.read_text())
        self.assertNotIn("wiring prompt", self.shell(script, CHOICE="back").stdout)

    def test_stock_return_repair_only_offers_ai_for_existing_guard(self):
        self.snapshot.write_text('firmware=1.1.8.0\nmodel=K2 Plus\nsetup=stock-probe\noption=nozzle-usb-cartographer\n')
        result = self.shell("""
extra_line() { :; }
ota_component_ready() {
    [ "$1" != nozzle-usb-cartographer ] || [ -f "$MIGRATION_STATE_DIR/repaired" ]
}
sh() {
    echo "repair $2"
    [ "$2" = --restore-stock-ai ] && touch "$MIGRATION_STATE_DIR/repaired"
}
migration_mark_component_current() { echo "record $1"; }
ota_review
""")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("repair --restore-stock-ai", result.stdout)
        self.assertIn("record nozzle-usb-cartographer", result.stdout)
        self.assertNotIn("--ota-repair", result.stdout)

    def test_nested_idle_check_during_ota_repair(self):
        harness = """
. scripts/stock_nozzle_camera.sh
python3() { "$TEST_PYTHON" "$@"; }
stock_nozzle_camera_curl() {
    if [ -e "$MIGRATION_STATE_DIR/queried" ]; then echo "$SECOND"; else echo "$FIRST"; fi
    touch "$MIGRATION_STATE_DIR/queried"
}
stock_nozzle_camera_require_idle "$ACTION"
"""
        def response(state):
            return json.dumps({"result": {"status": {"print_stats": {"state": state}}}})

        unknown = '{"error":{"message":"Klippy not ready"}}'
        for first, second, ota, action, answer, success, prompted in (
            (response("standby"), unknown, "1", "repair", "", True, False),
            (response("printing"), unknown, "1", "repair", "y", False, False),
            (response("paused"), unknown, "1", "repair", "y", False, False),
            (unknown, unknown, "0", "repair", "y", False, False),
            (unknown, unknown, "1", "", "y", False, False),
            (unknown, unknown, "1", "repair", "", False, True),
            (unknown, unknown, "1", "repair", "n", False, True),
            (unknown, unknown, "1", "repair", "y", True, True),
            (unknown, response("printing"), "1", "repair", "y", False, True),
            (unknown, response("paused"), "1", "repair", "y", False, True),
        ):
            with self.subTest(first=first, second=second, ota=ota, action=action, answer=answer):
                (self.state / "queried").unlink(missing_ok=True)
                result = self.shell(harness, answer + "\n", FIRST=first, SECOND=second,
                                    K2_OTA_ACTIVITY_CONFIRM=ota, ACTION=action,
                                    TEST_PYTHON=Path(sys.executable).as_posix())
                self.assertEqual(result.returncode == 0, success, result.stdout + result.stderr)
                self.assertEqual("Continue?" in result.stdout, prompted)

    def test_moonraker_recovery_owns_restart_when_both_repairs_are_queued(self):
        script = """
INSTALLER_DIR=$PWD
OTA_REVIEW_ACTIVE=1
migration_require_idle() { return 0; }
migration_reconcile_fluidd_layout() { return 0; }
migration_mark_component_current() { echo "current $1"; }
sh() {
    echo "run ${1##*/features/} ${2:-}"
    case "$1" in */moonraker/install.sh) return "$SERVICE_STATUS" ;; *) return 0 ;; esac
}
migration_apply_components "$MIGRATION_STATE_DIR/plan"
"""
        plan = self.state / "plan"
        plan.write_bytes(b"better-init\n")
        standalone = self.shell(script, SERVICE_STATUS="0")
        self.assertEqual(standalone.returncode, 0, standalone.stderr)
        self.assertNotIn("--defer-moonraker-service", standalone.stdout)
        plan.write_bytes(b"better-init\nmoonraker-service\n")
        for status in (0, 1):
            with self.subTest(status=status):
                result = self.shell(script, SERVICE_STATUS=str(status))
                self.assertIn("run better-init/install.sh --defer-moonraker-service", result.stdout)
                self.assertIn("run moonraker/install.sh --restore-service", result.stdout)
                self.assertEqual(result.returncode, status, result.stderr)
                self.assertEqual("current better-init" in result.stdout, status == 0)
                self.assertEqual("Final protected restart" in result.stdout, status == 0)

    def test_failed_ota_does_not_restart_with_partial_configuration(self):
        plan = self.state / "plan"
        plan.write_text("better-init\nmoonraker-service\nfluidd\nscrews_tilt_adjust\nmacros\n")
        pending = self.state / "settings-restart-pending"
        pending.touch()
        script = """
INSTALLER_DIR=$PWD
OTA_REVIEW_ACTIVE=1
migration_require_idle() { return 0; }
migration_repair_component() { echo "repair $1"; [ "$1" != fluidd ] || [ "$RETRY" = yes ]; }
migration_restart_moonraker() { echo 'restart moonraker'; }
migration_reconcile_fluidd_layout() { return 0; }
migration_mark_component_current() { echo "current $1"; }
sh() { echo "restart $1"; }
migration_apply_components "$MIGRATION_STATE_DIR/plan"
"""
        failed = self.shell(script, RETRY="no")
        self.assertNotEqual(failed.returncode, 0)
        self.assertIn("repair fluidd", failed.stdout)
        self.assertIn("[3/5] Refreshing Fluidd", failed.stdout)
        self.assertNotIn("[4/5]", failed.stdout)
        self.assertNotIn("repair screws_tilt_adjust", failed.stdout)
        self.assertNotIn("restart ", failed.stdout)
        self.assertNotIn("current ", failed.stdout)
        self.assertTrue(pending.exists())
        retry = self.shell(script, RETRY="yes")
        self.assertEqual(retry.returncode, 0, retry.stderr)
        self.assertLess(retry.stdout.index("repair macros"), retry.stdout.index("Final protected restart"))
        self.assertEqual(retry.stdout.count("klippy_code_restart.sh"), 1)
        self.assertIn("[5/5] Refreshing Macros", retry.stdout)
        self.assertIn("[1/5] Checking Improved Init", retry.stdout)
        self.assertIn("[5/5] Checking Macros", retry.stdout)
        self.assertIn("current fluidd", retry.stdout)
        self.assertFalse(pending.exists())

    def test_ota_restores_bridge_and_updater_around_existing_k2_ui(self):
        home = self.state / "home"
        ui = home / "fluidd"
        ui.mkdir(parents=True)
        config = home / "printer_data/config"
        config.mkdir(parents=True)
        components = home / "moonraker/moonraker/components"
        components.mkdir(parents=True)
        main = config / "moonraker.conf"
        main.write_text("[server]\n# local setting\n")
        version = "v1.39.0-k2.3"
        (ui / ".version").write_text(version)
        (ui / "release_info.json").write_text(json.dumps(dict(
            version=version, project_owner="Rcpilot33", project_name="fluidd")))
        (ui / "index.html").write_text("existing K2 UI")
        for marker, value in (("k2-settings-api", "1"), ("k2-device-cards-api", "1"),
                              ("k2-ui-overlay-support", "8")):
            (ui / (marker + ".txt")).write_text(value)
        completed = self.state / "completed-migrations"
        receipts = "fluidd-stale-update-cache-v2\nfluidd-bridge-on-demand-v13\n"
        completed.write_text(receipts)
        fixture = self.state / "update.sh"
        fixture.write_bytes((ROOT / "installer/menus/update.sh").read_bytes().replace(
            b"/usr/share/fluidd", b"$HOME/fluidd"))
        script = """
. "$MIGRATION_STATE_DIR/update.sh"
INSTALLER_DIR=$PWD
export HOME="$MIGRATION_STATE_DIR/home"
OTA_REVIEW_ACTIVE=1
awk() { echo "$HOME"; }
sh() { echo "would install $1"; return 1; }
python3() { "$TEST_PYTHON" "$@"; }
migration_repair_component fluidd
"""
        for _ in range(2):
            result = self.shell(script, TEST_PYTHON=Path(sys.executable).as_posix())
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertNotIn("would install", result.stdout)
            self.assertEqual((ui / "index.html").read_text(), "existing K2 UI")
            self.assertEqual((ui / ".version").read_text(), version)
            self.assertEqual((components / "k2_device.py").read_bytes(),
                             (ROOT / "features/fluidd/k2_device.py").read_bytes())
            self.assertIn("# local setting", main.read_text())
            for include in ("updates/fluidd.cfg", "k2_device.conf"):
                self.assertTrue((config / include).is_file())
                self.assertEqual(main.read_text().count("[include " + include + "]"), 1)
            self.assertEqual(completed.read_text(), receipts)
        (ui / "k2-settings-api.txt").unlink()
        result = self.shell(script, TEST_PYTHON=Path(sys.executable).as_posix())
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("would install", result.stdout)

    def test_changed_firmware_and_manual_review_do_not_pull(self):
        dispatch = """
clear() { :; }
press_enter() { :; }
run_logged_install() { echo "ACTION $1"; }
migration_pull_installer() { echo "ACTION pull"; }
bootstrap_home_ready() { return 1; }
menu_update_installer
"""
        for choice, fw, action in (("1", "1.1.8.0", "ota-review"),
                                   ("1", "1.1.5.5", "pull"), ("4", "1.1.5.5", "ota-review")):
            with self.subTest(choice=choice, fw=fw):
                result = self.shell(dispatch, choice + "\n0\n", FW=fw)
                self.assertEqual(result.returncode, 0, result.stderr)
                actions = [line.split("ACTION ")[1] for line in result.stdout.splitlines() if "ACTION " in line]
                self.assertEqual(actions, [action])

    def test_standard_files_only_update_preserves_pending_review(self):
        original = self.snapshot.read_bytes()
        result = self.shell("""
clear() { :; }
migration_pull_installer() { echo "pull review=$1"; }
menu_review_setup() { echo unexpected-review; }
menu_update_installer
""", "3\ny\n0\n", FW="1.1.8.16", K2_PRINTER_MODEL="F021")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("pull review=no", result.stdout)
        self.assertNotIn("unexpected-review", result.stdout)
        self.assertEqual(self.snapshot.read_bytes(), original)

    def test_preflight_rechecks_repair_and_denies_changes_during_print(self):
        script = """
ota_bootstrap_check() { [ -e "$MIGRATION_STATE_DIR/repaired" ]; }
migration_require_idle() { [ "$ACTIVITY" = idle ]; }
confirm() { return 0; }
run_logged_install() { [ "$1" = bootstrap-repair ] && touch "$MIGRATION_STATE_DIR/repaired"; }
ota_bootstrap_preflight
echo "pending=$bootstrap_needs_review"
"""
        self.assertIn("pending=1", self.shell(script, ACTIVITY="printing").stdout)
        self.assertFalse((self.state / "repaired").exists())
        self.assertIn("pending=0", self.shell(script, ACTIVITY="idle").stdout)
        self.assertTrue((self.state / "repaired").exists())

    def test_first_update_opens_setup_review_on_reload(self):
        self.snapshot.unlink()
        marker = self.state / "review-after-reload"
        dispatch = """
is_macros() { return 0; }
has_cartographer_configuration() { return 0; }
bootstrap_home_ready() { return 1; }
press_enter() { :; }
run_logged_install() { shift; "$@"; }
ota_detect_options() { :; }
ota_settings() { if [ "$1" = save ]; then touch "$MIGRATION_STATE_DIR/settings-$2.zip"; fi; }
menu_update_results() { echo UPDATE_RESULTS; }
migration_offer_on_startup
"""
        self.assertEqual(self.shell(dispatch).stdout, "")
        marker.touch()
        cancelled = self.shell(dispatch, "0\n")
        self.assertIn("Select the previously installed setup", cancelled.stdout)
        self.assertNotIn("UPDATE_RESULTS", cancelled.stdout)
        self.assertFalse(marker.exists())
        self.assertFalse(self.snapshot.exists())
        marker.touch()
        reviewed = self.shell(dispatch, "2\n\n")
        self.assertEqual(reviewed.returncode, 0, reviewed.stderr)
        self.assertIn("Verified cartographer", reviewed.stdout + reviewed.stderr)
        self.assertIn("UPDATE_RESULTS", reviewed.stdout)
        self.assertIn("setup=cartographer", self.snapshot.read_text())
        marker.touch()
        self.assertEqual(self.shell(dispatch).stdout.strip(), "UPDATE_RESULTS")

    def test_update_reload_offers_missing_registration_on_verified_firmware(self):
        self.snapshot.write_text("firmware=1.1.8.0\nsetup=cartographer\nstate=verified\n")
        (self.state / "settings-cartographer.zip").touch()
        (self.state / "review-after-reload").touch()
        result = self.shell("""
has_cartographer_configuration() { return 0; }
ota_component_ready() { [ "$1" != cartographer-registration ]; }
ota_settings() { return 0; }
extra_line() { :; }
press_enter() { :; }
bootstrap_home_ready() { return 1; }
run_logged_install() { shift; "$@"; }
confirm() { echo "$1"; return 1; }
menu_update_results() { echo UPDATE_RESULTS; }
migration_offer_on_startup
""")
        self.assertIn("Missing or incomplete components:\ncartographer-registration", result.stdout)
        self.assertIn("Repair the listed automatic components", result.stdout)
        self.assertNotIn("UPDATE_RESULTS", result.stdout)

    def test_first_review_adopts_previously_installed_extras(self):
        self.snapshot.unlink()
        result = self.shell("ota_detect_options() { :; }; ota_review", "1\nmaterial-z-offsets\n")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("option=material-z-offsets", self.snapshot.read_text())

    def test_probe_specific_options_on_first_review_backup_and_existing_snapshot(self):
        stock = {"global-prtouch-offsets", "plate-aware-mesh", "prtouch-adaptive-mesh"}
        carto = {"global-touch-offsets", "cartographer-plate-workflow"}
        detected = stock | carto | {"material-z-offsets"}
        for setup, choice, model, label, allowed in (
            ("cartographer", "2", "F012", "K2 Pro", carto),
            ("stock-probe", "1", "F008", "K2 Plus", stock),
        ):
            with self.subTest(setup=setup):
                harness = "ota_detect_options() { printf '%s\\n' " + " ".join(sorted(detected)) + "; }\n"
                if setup == "cartographer":
                    harness += "has_cartographer_configuration() { return 0; }\n"
                expected = allowed | {"material-z-offsets"}
                for command, saved in (("ota_review", False), ("ota_save_before_update", False),
                                       ("ota_review", True)):
                    self.snapshot.unlink(missing_ok=True)
                    answers = choice + "\n\n"
                    if saved:
                        self.snapshot.write_text("setup=" + setup + "\n" +
                                                 "".join("option=" + x + "\n" for x in detected))
                        answers = ""
                    result = self.shell(harness + command, answers, K2_PRINTER_MODEL=model)
                    self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                    lines = self.snapshot.read_text().splitlines()
                    self.assertIn("model=" + label, lines)
                    self.assertEqual({s[7:] for s in lines if s.startswith("option=")}, expected)

    def test_missing_fluidd_grouping_can_be_restored_after_runtime_is_ready(self):
        script = """
python3() { case "$1" in */verify_fluidd_layout.py) return 1 ;; *) return 0 ;; esac; }
confirm() { [ "$CONSENT" = yes ]; }
migration_reconcile_fluidd_layout() { echo "Restored group $1"; }
ota_review
"""
        original = self.snapshot.read_bytes()
        self.assertNotEqual(self.shell(script, CONSENT="no").returncode, 0)
        self.assertEqual(self.snapshot.read_bytes(), original)
        result = self.shell(script, CONSENT="yes")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Restored group macros", result.stdout)

    def test_saved_settings_survive_review_and_retry_without_changing_printer_cfg(self):
        cfg = self.state / "config"
        custom = cfg / "custom"
        custom.mkdir(parents=True)
        native = cfg / "printer.cfg"
        native.write_bytes(b"#*# SAVE_CONFIG\n#*# z_offset = 0.025\n")
        overrides = custom / "overrides.cfg"
        table = custom / "prtouch_global_z.json"
        mode = custom / "prtouch_mesh_mode.json"
        mode.write_bytes(b'{"mode":"SAVED"}')
        overrides.write_bytes(b"variable_offset_PETG: 0.012\n")
        table.write_bytes(b'{"version":1,"offsets":{"default":0.0}}\n')
        archive = self.state / "settings-stock-probe.zip"
        harness = """
INSTALLER_DIR=$PWD
python3() {
    case "$1" in */ota_settings.py) "$TEST_PYTHON" "$@" ;; *) return 0 ;; esac
}
ota_detect_options() { echo global-prtouch-offsets; }
migration_require_idle() { [ "$ACTIVITY" = idle ]; }
sh() { echo "protected restart" >> "$MIGRATION_STATE_DIR/restarts"; }
"""
        def run(command, answers="", fw="1.1.8.0", activity="idle"):
            return self.shell(harness + command, answers, FW=fw, ACTIVITY=activity,
                              PRINTER_CFG_DIR=cfg.as_posix(), TEST_PYTHON=Path(sys.executable).as_posix())

        (self.state / "review-after-reload").touch()
        saved = run("""
press_enter() { :; }
bootstrap_home_ready() { return 1; }
run_logged_install() { shift; "$@"; }
menu_update_results() { :; }
migration_offer_on_startup
""", fw="1.1.5.5")
        self.assertEqual(saved.returncode, 0, saved.stderr)
        self.assertTrue(archive.is_file())
        self.assertEqual(run("ota_save_before_update", "y\n", fw="1.1.5.5").returncode, 0)
        with zipfile.ZipFile(archive) as z:
            self.assertIn(b"option=global-prtouch-offsets", z.read("verified-setup"))
            self.assertEqual(z.read(mode.name), mode.read_bytes())
            self.assertNotIn("printer.cfg", z.namelist())
        original = archive.read_bytes()
        table.unlink()
        mode.unlink()
        overrides.write_bytes(b"variable_offset_PETG: 0.0\n")
        self.assertNotEqual(run("ota_review", activity="printing").returncode, 0)
        self.assertFalse(table.exists())
        cancelled = run("ota_review", "k\n\n")
        self.assertNotEqual(cancelled.returncode, 0)
        self.assertIn("-variable_offset_PETG: 0.0", cancelled.stdout)
        self.assertIn("+variable_offset_PETG: 0.012", cancelled.stdout)
        self.assertEqual(overrides.read_bytes(), b"variable_offset_PETG: 0.0\n")
        self.assertFalse(table.exists())
        self.assertNotEqual(run("ota_review", "y\n\n").returncode, 0)
        self.assertEqual(overrides.read_bytes(), b"variable_offset_PETG: 0.012\n")
        completed = run("ota_review", "y\ny\n")
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertEqual(mode.read_bytes(), b'{"mode":"SAVED"}')
        self.assertEqual(table.read_bytes(), b'{"version":1,"offsets":{"default":0.0}}\n')
        self.assertEqual(native.read_bytes(), b"#*# SAVE_CONFIG\n#*# z_offset = 0.025\n")
        self.assertEqual(archive.read_bytes(), original)
        self.assertEqual((self.state / "restarts").read_text().splitlines(), ["protected restart"])
        self.assertFalse((self.state / "settings-restart-pending").exists())
        overrides.write_bytes(b"variable_offset_PETG: 0.017\n")
        self.assertEqual(run("ota_save_before_update", "y\n").returncode, 0)
        self.assertEqual(archive.with_suffix(".previous.zip").read_bytes(), original)
        with zipfile.ZipFile(archive) as z:
            self.assertEqual(z.read("overrides.cfg"), overrides.read_bytes())

    def test_cartographer_settings_restore_before_scan_after_custom_directory_loss(self):
        cfg = self.state / "config"
        custom = cfg / "custom"
        custom.mkdir(parents=True)
        files = {"overrides.cfg": "y_offset: 12\n", "cartographer.cfg": "[cartographer]\nserial: /dev/cartographer\n",
                 "plate-workflow-slicers.json": '{"slicers":["orca"]}\n', "kamp_settings.cfg": "variable_flow_rate: 12\n"}
        for name, value in files.items():
            (custom / name).write_text(value)
        self.snapshot.unlink()
        harness = """
INSTALLER_DIR=$PWD
python3() { case "$1" in */ota_settings.py) "$TEST_PYTHON" "$@" ;; *) return 0 ;; esac; }
ota_detect_options() { echo cartographer-plate-workflow; }
has_cartographer_configuration() { [ -s "$PRINTER_CFG_DIR/custom/cartographer.cfg" ]; }
migration_require_idle() { return 0; }
sh() { return 0; }
"""
        env = dict(PRINTER_CFG_DIR=cfg.as_posix(), TEST_PYTHON=Path(sys.executable).as_posix())
        historical = """
ota_component_ready() { case "$1" in moonraker-source|cartographer) return 1 ;; *) return 0 ;; esac; }
"""
        saved = self.shell(harness + historical + "ota_save_before_update", FW="1.1.6.4", **env)
        self.assertEqual(saved.returncode, 0, saved.stderr)
        baseline = self.snapshot.read_bytes()
        self.assertIn(b"state=captured", baseline)
        with zipfile.ZipFile(self.state / "settings-cartographer.zip") as backup:
            self.assertEqual(backup.read("verified-setup"), baseline)
            self.assertIn(b"option=cartographer-plate-workflow", baseline)
        check = self.shell(harness + historical + 'ota_setup_installed cartographer', FW="1.1.6.4", **env)
        self.assertNotEqual(check.returncode, 0)
        self.assertIn("moonraker-source\ncartographer", check.stdout + check.stderr)
        self.assertEqual(self.snapshot.read_bytes(), baseline)
        self.assertNotEqual(self.shell(harness + "ota_save_before_update", **env).returncode, 0)
        self.assertEqual(self.snapshot.read_bytes(), baseline)
        shutil.rmtree(custom)
        restored = self.shell(harness + "ota_review", "y\n" * len(files), **env)
        self.assertEqual(restored.returncode, 0, restored.stderr)
        self.assertIn("state=verified", self.snapshot.read_text())
        self.assertEqual({p.name: p.read_text() for p in custom.iterdir()}, files)


if __name__ == "__main__":
    unittest.main()
