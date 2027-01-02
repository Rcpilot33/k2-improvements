"""Exercise mount selection with mocked Moonraker and protected restart."""

import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[3]
BASH = shutil.which("bash") or "C:/Program Files/Git/bin/bash.exe"


@unittest.skipUnless(Path(BASH).exists(), "bash required")
class MountActivationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="k2-mount-activation-")
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        geometry = self.base / "features/cartographer/mesh_limits.sh"
        geometry.parent.mkdir(parents=True)
        geometry.write_bytes((ROOT / "features/cartographer/mesh_limits.sh").read_text().encode("utf-8"))
        self.bin = self.base / "bin"
        self.bin.mkdir()
        model = self.bin / "get_sn_mac.sh"
        model.write_bytes(b'#!/bin/sh\necho "$TEST_PRINTER_MODEL"\n')
        model.chmod(0o755)
        self.picker = self.base / "installer/extras/cartographer-offset-setup/install.sh"
        self.picker.parent.mkdir(parents=True)
        self.picker.write_bytes(
            (ROOT / "installer/extras/cartographer-offset-setup/install.sh").read_text().encode("utf-8"))
        scripts = self.base / "scripts"
        scripts.mkdir()
        shutil.copyfile(ROOT / "scripts/stock_nozzle_camera.sh", scripts / "stock_nozzle_camera.sh")
        (scripts / "firmware_restart.sh").write_bytes(
            b'if [ "${K2_DEFER_FIRMWARE_RESTART:-0}" = 1 ]; then\n'
            b' echo "I: deferring FIRMWARE_RESTART until the full setup is complete"\n'
            b' exit 0\nfi\n'
            b'echo restart >> "$TEST_RESTART_LOG"\n'
            b'exit "${TEST_RESTART_STATUS:-0}"\n')
        self.custom = self.base / "config/custom"
        self.custom.mkdir(parents=True)
        (self.custom.parent / "printer.cfg").write_text(
            "[stepper_y]\nposition_endstop: -6.2\nposition_min: -6.2\n"
        )
        self.baseline = (
            "[cartographer]\nx_offset: 0\ny_offset: -15\n"
            "[bed_mesh]\nmesh_min: 10, 5\nmesh_max: 340, 330\n"
            "[stepper_y]\nposition_endstop: -0.4\nposition_min: -0.4\n"
        )
        (self.custom / "cartographer.cfg").write_text(self.baseline)
        self.overrides = self.custom / "overrides.cfg"
        self.original = "[bed_mesh]\nprobe_count: 15, 15\n[extruder]\npressure_advance: 0.05\n"
        self.overrides.write_text(self.original)
        self.restart_log = self.base / "restart.log"
        self.klipper = self.base / "klipper"
        guard = self.klipper / "klippy/extras/k2_cartographer_scan_guard.py"
        guard.parent.mkdir(parents=True)
        shutil.copyfile(ROOT / "features/cartographer/k2_cartographer_scan_guard.py", guard)
        self.query_log = self.base / "query.log"
        self.curl = self.base / "fake-curl"
        self.curl.write_bytes(
            b'#!/bin/sh\necho query >> "$TEST_QUERY_LOG"\n'
            b'printf "%s\\n" "$TEST_ACTIVITY_JSON"\n'
            b'exit "${TEST_QUERY_STATUS:-0}"\n')
        subprocess.run([BASH, "-c", 'chmod +x "$1"', "test", self.curl.as_posix()], check=True)

    def run_picker(self, choice="3\n", state="standby", **extra_env):
        env = dict(
            os.environ, PRINTER_CFG_DIR=self.custom.parent.as_posix(),
            PATH=str(self.bin) + os.pathsep + os.environ["PATH"], TEST_PRINTER_MODEL="F008",
            K2_CURL=self.curl.as_posix(), K2_DEFER_FIRMWARE_RESTART="0",
            TEST_RESTART_LOG=self.restart_log.as_posix(),
            TEST_QUERY_LOG=self.query_log.as_posix(),
            KLIPPER_DIR=self.klipper.as_posix(),
            TEST_ACTIVITY_JSON='{"result":{"status":{"print_stats":{"state":"' + state + '"}}}}',
        )
        env.update(extra_env)
        result = subprocess.run(
            [BASH, self.picker.as_posix()], input=choice.encode(), env=env,
            capture_output=True, timeout=15,
        )
        result.stdout = result.stdout.decode()
        result.stderr = result.stderr.decode()
        return result

    def test_default_picker_credits_stranula_without_rewriting_existing_settings(self):
        result = self.run_picker("1\n")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("Current profile: Stranula/default", result.stdout)
        self.assertIn("1. Stranula/default", result.stdout)
        self.assertIn("Stranula/default is already configured - no change", result.stdout)
        self.assertEqual(self.overrides.read_text(), self.original)
        self.assertFalse(self.restart_log.exists())

    def test_offset_label_uses_effective_settings_after_installer_update(self):
        script = ROOT / "installer/detect/features.sh"

        def label():
            return subprocess.check_output(
                [BASH, "-c", '. "$1" && detect_carto_offset_label', "test", script.as_posix()],
                env=dict(os.environ, PRINTER_CFG_DIR=self.custom.parent.as_posix()),
                text=True,
            ).strip()

        self.assertEqual(label(), "Stranula (x=0 y=-15)")
        for y, expected in ((12, "JimmyV final no 3DO"), (7, "custom")):
            self.overrides.write_text(self.original + f"[cartographer]\ny_offset: {y}\n")
            self.assertEqual(label(), f"{expected} (x=0 y={y})")
        (self.custom / "cartographer.cfg").unlink()
        self.assertEqual(label(), "(no cartographer)")

    def test_changed_profile_restarts_once_and_preserves_other_settings(self):
        result = self.run_picker()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.restart_log.read_text().splitlines(), ["restart"])
        self.assertIn("mount settings are active", result.stdout)
        saved = self.overrides.read_text()
        for setting in ("y_offset: 12", "mesh_min: 5, 12", "position_min: -6.2",
                        "mesh_max: 345, 340", "probe_count: 15, 15", "pressure_advance: 0.05"):
            self.assertIn(setting, saved)
        self.assertEqual((self.custom / "cartographer.cfg").read_text(), self.baseline)
        self.assertEqual(len(list(self.custom.glob("overrides.cfg.before-cartographer-offset-*"))), 1)

    def test_pro_mount_limits_and_return_to_stranula(self):
        # Exercise the managed baseline render used before the mount picker.
        carto = ROOT / "features/cartographer"
        script = ('get_sn_mac.sh() { echo F012; }\n. "$1/mesh_limits.sh" && '
                  'render_cartographer_config "$1/cartographer.cfg" /dev/ttyACM0')
        baseline = subprocess.check_output([BASH, "-c", script, "test", carto.as_posix()], text=True)
        self.assertIn("mesh_max: 290, 280", baseline)
        self.assertIn("zero_reference_position: 150, 150", baseline)
        self.assertIn("[gcode_macro _HOME_Z]", baseline)
        self.assertIn("printer.configfile.settings.bed_mesh.zero_reference_position", baseline)
        plus = subprocess.check_output([BASH, "-c", script.replace("echo F012", "echo F008"),
                                        "test", carto.as_posix()], text=True)
        self.assertNotIn("[gcode_macro _HOME_Z]", plus)
        self.assertIn("zero_reference_position: 175, 175", plus)
        self.assertIn("[stepper_y]\nposition_endstop: -0.7\nposition_min: -0.7\n", baseline)
        (self.custom.parent / "printer.cfg").write_text(
            "[stepper_y]\nposition_endstop: -6.5\nposition_min: -6.5\n")
        self.assertIn("mesh_min: 10, 5", baseline)
        self.assertIn("serial: /dev/ttyACM0", baseline)
        (self.custom / "cartographer.cfg").write_bytes(baseline.encode("utf-8"))
        for choice, y in ((2, 36), (3, 12), (4, 17)):
            result = self.run_picker(f"{choice}\nn\n", TEST_PRINTER_MODEL="F012")
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            saved = self.overrides.read_text()
            self.assertIn("mesh_max: 295, 290", saved)
            self.assertIn("position_endstop: -6.5\n", saved)
            self.assertIn("position_min: -6.5\n", saved)
            self.assertIn(f"mesh_min: 5, {y}\n", saved)
        result = self.run_picker("1\n", TEST_PRINTER_MODEL="F012")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("applied Stranula/default", result.stdout)
        self.assertNotIn("mesh_max:", self.overrides.read_text())
        self.assertNotIn("[stepper_y]", self.overrides.read_text())
        self.assertEqual((self.custom / "cartographer.cfg").read_text(), baseline)

    def test_standard_custom_mount_rejects_pro_travel(self):
        original = self.overrides.read_bytes()
        for bounds in ("290,280", "120,240"):
            result = self.run_picker(f"5\n0\n-15\n10,5\n{bounds}\n2\n", TEST_PRINTER_MODEL="F021")
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("K2 Standard mesh", result.stderr)
            self.assertEqual(self.overrides.read_bytes(), original)

    def test_standard_mount_limits_and_return_to_stranula(self):
        # Exercise the managed baseline render used before the mount picker.
        carto = ROOT / "features/cartographer"
        script = ('get_sn_mac.sh() { echo F021; }\n. "$1/mesh_limits.sh" && '
                  'render_cartographer_config "$1/cartographer.cfg" /dev/ttyACM0')
        baseline = subprocess.check_output([BASH, "-c", script, "test", carto.as_posix()], text=True)
        self.assertIn("mesh_max: 250, 240", baseline)
        self.assertIn("zero_reference_position: 130, 130", baseline)
        self.assertIn("[gcode_macro _HOME_Z]", baseline)
        self.assertIn("printer.configfile.settings.bed_mesh.zero_reference_position", baseline)
        plus = subprocess.check_output([BASH, "-c", script.replace("echo F021", "echo F008"),
                                        "test", carto.as_posix()], text=True)
        self.assertNotIn("[gcode_macro _HOME_Z]", plus)
        self.assertIn("zero_reference_position: 175, 175", plus)
        self.assertIn("[stepper_y]\nposition_endstop: 2.8\nposition_min: 2.8\n", baseline)
        (self.custom.parent / "printer.cfg").write_text(
            "[stepper_y]\nposition_endstop: -3\nposition_min: -3\n")
        self.assertIn("mesh_min: 10, 5", baseline)
        self.assertIn("serial: /dev/ttyACM0", baseline)
        (self.custom / "cartographer.cfg").write_bytes(baseline.encode("utf-8"))
        for choice, y in ((2, 36), (3, 12), (4, 17)):
            result = self.run_picker(f"{choice}\n", TEST_PRINTER_MODEL="F021")
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            saved = self.overrides.read_text()
            self.assertIn("mesh_max: 255, 250", saved)
            self.assertIn("position_endstop: -3\n", saved)
            self.assertIn("position_min: -3\n", saved)
            self.assertIn(f"mesh_min: 5, {y}\n", saved)
        result = self.run_picker("1\n", TEST_PRINTER_MODEL="F021")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertNotIn("mesh_max:", self.overrides.read_text())
        self.assertNotIn("[stepper_y]", self.overrides.read_text())
        self.assertEqual((self.custom / "cartographer.cfg").read_text(), baseline)

    def test_front_travel_is_opt_in_for_each_jimmyv_mount(self):
        for choice, offset, mesh_y, profile in (
                ('2', 36, 30, 'jimmyv_legacy'),
                ('3', 12, 6, 'jimmyv_final_12'),
                ('4', 17, 11, 'jimmyv_final_17')):
            with self.subTest(choice=choice):
                result = self.run_picker(choice + '\ny\n')
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                saved = self.overrides.read_text()
                self.assertIn(f'mount_profile: {profile}', saved)
                self.assertIn('mesh_front_travel: 6', saved)
                self.assertIn(f'mesh_min: 5, {mesh_y}', saved)
                self.assertIn(f'y_offset: {offset}', saved)
                self.assertIn('position_endstop: -6.2', saved)
                self.assertIn('probe_count: 15, 15', saved)
                self.assertEqual((self.custom / 'cartographer.cfg').read_text(), self.baseline)

    def test_switch_to_3do_keeps_reduced_max_and_repeat_is_a_noop(self):
        self.assertEqual(self.run_picker('3\ny\n').returncode, 0)
        limit = 'mesh_max: 335, 330  # edge clearance'
        original = self.overrides.read_text().replace('mesh_max: 345, 340', limit)
        self.overrides.write_text(original)
        result = self.run_picker('4\ny\n\n')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn('Keeping mesh_max: 335, 330', result.stdout)
        saved = self.overrides.read_text()
        self.assertIn(limit, saved)
        self.assertEqual(saved.count('mesh_max:'), 1)
        self.assertIn('mesh_min: 5, 11', saved)
        self.assertIn('mount_profile: jimmyv_final_17', saved)
        self.assertIn('y_offset: 17', saved)
        self.restart_log.unlink()
        result = self.run_picker('4\ny\nn\n')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.overrides.read_text(), saved)
        self.assertFalse(self.restart_log.exists())

    def test_smaller_limits_survive_repair_unless_explicitly_reset(self):
        for model, limit, preset in (('F008', '340, 335', '345, 340'),
                                     ('F012', '290.5,290', '295, 290')):
            with self.subTest(model=model):
                current = self.original.replace('[bed_mesh]\n', '[bed_mesh]\nmesh_max: ' + limit + '\n')
                self.overrides.write_text(current + '[cartographer]\ny_offset: 17\n')
                result = self.run_picker('4\nn\n\n', TEST_PRINTER_MODEL=model,
                                         K2_DEFER_FIRMWARE_RESTART='1')
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertIn('mesh_max: ' + limit, self.overrides.read_text())
                self.assertIn('mesh_min: 5, 17', self.overrides.read_text())
                self.assertFalse(self.restart_log.exists())
                result = self.run_picker('4\nn\ny\n', TEST_PRINTER_MODEL=model)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertIn('mesh_max: ' + preset, self.overrides.read_text())
                self.assertNotIn('mesh_max: ' + limit, self.overrides.read_text())
                self.restart_log.unlink()

    def test_invalid_or_cross_model_limits_require_explicit_reset(self):
        for limit in ('335, 330', '295, 291', '140, 285', '295, bad', '290,285,280'):
            with self.subTest(limit=limit):
                current = self.original.replace('[bed_mesh]\n', '[bed_mesh]\nmesh_max: ' + limit + '\n')
                self.overrides.write_text(current)
                result = self.run_picker('4\nn\n\n', TEST_PRINTER_MODEL='F012')
                self.assertIn('cancelled', result.stdout)
                self.assertEqual(self.overrides.read_text(), current)
                self.assertFalse(self.query_log.exists())
                self.assertFalse(self.restart_log.exists())

    def test_disabled_default_does_not_write_runtime_opt_in(self):
        result = self.run_picker()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertNotIn('mesh_front_travel:', self.overrides.read_text())
        self.assertIn('mesh_min: 5, 12', self.overrides.read_text())

    def test_disable_or_switch_to_stranula_removes_opt_in(self):
        for choice in ('3\nn\n', '1\n'):
            with self.subTest(choice=choice):
                self.assertEqual(self.run_picker('3\ny\n').returncode, 0)
                result = self.run_picker(choice)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                saved = self.overrides.read_text()
                self.assertNotIn('mesh_front_travel:', saved)
                self.assertNotIn('mount_profile:', saved)
                self.assertIn('pressure_advance: 0.05', saved)

    def test_enabled_reapply_is_a_noop_and_recognizes_mount(self):
        self.assertEqual(self.run_picker('3\ny\n').returncode, 0)
        self.restart_log.unlink()
        result = self.run_picker()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn('Current profile: JimmyV final back-mount without 3DO camera', result.stdout)
        self.assertIn('already configured - no change', result.stdout)
        self.assertFalse(self.restart_log.exists())

    def test_custom_mount_removes_previous_jimmyv_opt_in(self):
        self.assertEqual(self.run_picker('3\ny\n').returncode, 0)
        result = self.run_picker('5\n0\n12\n5, 12\n345, 340\n2\n')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertNotIn('mesh_front_travel:', self.overrides.read_text())
        self.assertNotIn('mount_profile:', self.overrides.read_text())
        self.assertNotIn('Clearance confirmed;', result.stdout)

    def test_missing_runtime_upgrade_or_insufficient_range_refuses_opt_in(self):
        guard = self.klipper / 'klippy/extras/k2_cartographer_scan_guard.py'
        guard.write_text('old guard\n')
        result = self.run_picker('3\ny\n')
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.overrides.read_text(), self.original)
        self.assertFalse(self.restart_log.exists())
        shutil.copyfile(ROOT / 'features/cartographer/k2_cartographer_scan_guard.py', guard)
        (self.custom.parent / 'printer.cfg').write_text(
            '[stepper_y]\nposition_endstop: -0.4\nposition_min: -0.4\n')
        result = self.run_picker('3\ny\n')
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.overrides.read_text(), self.original)

    def test_cancel_does_not_query_write_or_restart(self):
        result = self.run_picker("b\n")
        self.assertEqual(result.returncode, 0)
        self.assertEqual(self.overrides.read_text(), self.original)
        self.assertFalse(self.query_log.exists())
        self.assertFalse(self.restart_log.exists())

    def test_unchanged_selection_does_not_restart(self):
        self.assertEqual(self.run_picker().returncode, 0)
        self.restart_log.unlink()
        self.query_log.unlink()
        result = self.run_picker()
        self.assertEqual(result.returncode, 0)
        self.assertIn("already configured - no change", result.stdout)
        self.assertFalse(self.query_log.exists())
        self.assertFalse(self.restart_log.exists())

    def test_full_setup_defers_activation_without_idle_query(self):
        result = self.run_picker(K2_DEFER_FIRMWARE_RESTART="1", TEST_ACTIVITY_JSON="")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("deferring FIRMWARE_RESTART", result.stdout)
        self.assertNotIn("mount settings are active", result.stdout)
        self.assertIn("y_offset: 12", self.overrides.read_text())
        self.assertFalse(self.query_log.exists())
        self.assertFalse(self.restart_log.exists())

    def test_busy_and_unknown_activity_leave_config_unchanged(self):
        for state in ("printing", "paused", "unknown"):
            with self.subTest(state=state):
                result = self.run_picker(state=state)
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(self.overrides.read_text(), self.original)
                self.assertFalse(self.restart_log.exists())
                self.assertEqual(list(self.custom.glob("overrides.cfg.before-*")), [])

    def test_query_failure_does_not_accept_even_an_idle_response(self):
        result = self.run_picker(TEST_QUERY_STATUS="1")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.overrides.read_text(), self.original)
        self.assertFalse(self.restart_log.exists())

    def test_restart_failure_keeps_saved_settings_and_reports_inactive(self):
        result = self.run_picker(TEST_RESTART_STATUS="1")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("y_offset: 12", self.overrides.read_text())
        self.assertIn("power-cycle before homing", result.stderr)
        self.assertNotIn("mount settings are active", result.stdout)

    def test_full_setup_picker_invocation_has_deferral_flag(self):
        source = (ROOT / "installer/menus/install_all.sh").read_text()
        invocation = source.index('sh "$INSTALLER_DIR/installer/extras/cartographer-offset-setup/install.sh"')
        self.assertIn("K2_DEFER_FIRMWARE_RESTART=1", source[invocation - 100:invocation])


if __name__ == "__main__":
    unittest.main()
