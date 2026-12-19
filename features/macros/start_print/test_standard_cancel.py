"""Reproduce F021 SAVE_ENDPRINT without loading firmware or driving motors."""

import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest

from test_fast_stop import MODULE, FakeConfig, FakePrinter, FakeTemplate, SupportedGCode


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
BASH = shutil.which("bash") or "C:/Program Files/Git/bin/bash.exe"


class CancelGCode(SupportedGCode):
    def __init__(self, position, offsets):
        super().__init__()
        self.gcode_move = self
        self.last_position = list(position)
        self.base_position = list(offsets)
        self.absolute_coord = False
        self.stock_calls = 0

    def auto_protect_coordinate_system(self):
        self.stock_calls += 1
        if any(self.base_position[:3]):
            self.run_script_from_command("G1 X0 Y0")
            return True
        return False

    def run_script_from_command(self, line):
        self.executed.append(line)
        if line == "G90":
            self.absolute_coord = True

    def create_gcode_command(self, name, line, params):
        return SimpleNamespace(get_float=lambda key, default: float(params[key]))

    def cmd_G92(self, gcmd):
        # Creality's G92 uses last_position, including the extrusion origin.
        self.executed.append("G92")
        for i, axis in enumerate("XYZE"):
            self.base_position[i] = self.last_position[i] - gcmd.get_float(axis, None)

    def save_endprint(self):
        self.run_script_from_command("M400")
        recovered = self.auto_protect_coordinate_system()
        for command in ("TURN_OFF_HEATERS", "END_PRINT", "M400"):
            self.run_script_from_command(command)
        return recovered


class StandardCancelTests(unittest.TestCase):
    def install(self, gcode, minimum=2.8, standard=True, carto=True):
        printer = FakePrinter(gcode, SimpleNamespace(template=FakeTemplate()))
        if standard:
            printer.objects["gcode_macro _K2_STANDARD"] = object()
        if carto:
            printer.objects["cartographer"] = object()
        else:
            printer.objects["prtouch_v3"] = object()
        config = FakeConfig(printer)

        def getsection(section):
            self.assertEqual(section, "stepper_y")
            return SimpleNamespace(getfloat=lambda key, default: {"position_min": minimum}[key])

        config.getsection = getsection
        helper = MODULE.load_config(config)
        helper._handle_ready()
        hook = gcode.auto_protect_coordinate_system
        helper._handle_ready()
        self.assertEqual(hook, gcode.auto_protect_coordinate_system)

    def test_fresh_standard_cancel_recovers_without_travel_or_offset_drift(self):
        for xy in ((55.743, 81.327), (203.926, 213.079), (1e-10, 2.8)):
            with self.subTest(xy=xy):
                position = [*xy, 0.205, 3612.338]
                gcode = CancelGCode(position, [1., -2., -0.1, 19.])
                self.install(gcode)
                self.assertTrue(gcode.save_endprint())
                self.assertEqual(gcode.executed, [
                    "M400", "G90", "G92", "TURN_OFF_HEATERS", "END_PRINT", "M400"])
                self.assertEqual(gcode.last_position, position)
                self.assertEqual(gcode.base_position, [0., 0., 0., position[3]])
                self.assertTrue(gcode.absolute_coord)
                self.assertEqual(gcode.stock_calls, 0)
                self.assertFalse(gcode.save_endprint())
                self.assertEqual(gcode.executed.count("G92"), 1)

    def test_only_z_offset_also_triggers_recovery_without_homing(self):
        gcode = CancelGCode([0., 0., 0., 0.], [0., 0., 0.05, 0.])
        self.install(gcode, minimum=4.5)
        self.assertTrue(gcode.save_endprint())
        self.assertEqual(gcode.base_position, [0.] * 4)
        self.assertFalse(any(line.startswith("G1") for line in gcode.executed))

    def test_extrusion_only_offset_does_not_trigger_recovery(self):
        gcode = CancelGCode([10., 20., 5., 42.], [0., 0., 0., 1.])
        self.install(gcode)
        self.assertFalse(gcode.save_endprint())
        self.assertEqual(gcode.executed, ["M400", "TURN_OFF_HEATERS", "END_PRINT", "M400"])
        self.assertEqual(gcode.base_position[3], 1.)

    def test_other_models_and_y_zero_profiles_keep_native_handler(self):
        for standard, minimum, carto in ((False, 2.8, True), (True, 0., False),
                                         (True, -1., True), (True, 0., True)):
            with self.subTest(standard=standard, minimum=minimum, carto=carto):
                gcode = CancelGCode([10.] * 4, [1.] * 4)
                self.install(gcode, minimum, standard, carto)
                self.assertTrue(gcode.save_endprint())
                self.assertEqual(gcode.stock_calls, 1)

    def test_incompatible_firmware_stays_untouched(self):
        for attribute in ("cmd_G92", "create_gcode_command", "auto_protect_coordinate_system"):
            with self.subTest(attribute=attribute):
                gcode = CancelGCode([10.] * 4, [1.] * 4)
                setattr(gcode, attribute, None)
                original = gcode.auto_protect_coordinate_system
                self.install(gcode)
                self.assertEqual(gcode.auto_protect_coordinate_system, original)


@unittest.skipUnless(Path(BASH).exists(), "bash required")
class StandardInstallTests(unittest.TestCase):
    def test_fresh_refresh_and_custom_file_conflict(self):
        with tempfile.TemporaryDirectory(prefix="k2-standard-cancel-") as directory:
            root = Path(directory)
            extras = root / "klippy/extras"
            custom = root / "config/custom"
            for path in (extras, custom, root / "installer/detect", root / "scripts"):
                path.mkdir(parents=True)
            for suffix in ("py", "cfg"):
                shutil.copy(HERE / ("k2_start_print_fast_stop." + suffix), root)
            shutil.copy(ROOT / "scripts/ensure_included.py", root / "scripts")
            fw = ROOT / "installer/detect/printer_fw.sh"
            (root / "installer/detect/printer_fw.sh").write_bytes(
                fw.read_bytes() + b"\ndetect_printer_fw() { echo 1.1.8.3; }\n")
            (root / "klippy/gcode.py").write_bytes(
                b"def _process_commands(check_cancel=False):\n    cancel_pending = False\n")
            main = custom / "main.cfg"
            main.write_bytes(b"# user settings\n[include overrides.cfg]\n")
            installer = (HERE / "install_fast_stop.sh").read_bytes()
            (root / "install.sh").write_bytes(installer.replace(
                b"/tmp/k2-klippy-code-restart-required", b'"$INSTALLER_DIR/restart"'))
            env = dict(os.environ, K2_PRINTER_MODEL="F021", INSTALLER_DIR=root.as_posix(),
                       PRINTER_CFG_DIR=(root / "config").as_posix(), KLIPPER_DIR=root.as_posix(),
                       K2_PYTHON=Path(sys.executable).as_posix(),
                       FEATURES=(ROOT / "installer/detect/features.sh").as_posix())
            script = r'''
set -eu
. "$FEATURES"
is_start_print_fast_stop_eligible() { return 0; }
INSTALLER_DIR="$SOURCE_ROOT"
install_helper() {
    INSTALLER_DIR="$KLIPPER_DIR" sh "$KLIPPER_DIR/install.sh" --no-restart
}
install_helper
test -f "$KLIPPER_DIR/restart"
is_start_print_fast_stop
install_helper
is_start_print_fast_stop
'''
            env["SOURCE_ROOT"] = ROOT.as_posix()
            result = subprocess.run([BASH, "-c", script], capture_output=True,
                                    text=True, env=env, timeout=20)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(main.read_text(), "# user settings\n"
                             "[include k2_start_print_fast_stop.cfg]\n[include overrides.cfg]\n")
            helper = extras / "k2_start_print_fast_stop.py"
            helper.unlink()
            helper.write_bytes(b"# custom helper\n")
            result = subprocess.run([BASH, "-c", script], capture_output=True,
                                    text=True, env=env, timeout=20)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("differs from the managed Fast Stop helper", result.stderr)
            self.assertEqual(helper.read_bytes(), b"# custom helper\n")
