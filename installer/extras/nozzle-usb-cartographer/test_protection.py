"""Local temporary-file tests: never connect to or mutate a printer."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import configure
from k2_nozzle_camera_guard import CAMERA_FLAGS, K2NozzleCameraGuard, disable_camera_preferences

BASH = shutil.which("bash") or "C:/Program Files/Git/bin/bash.exe"


class ProtectionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="k2-nozzle-protection-")
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        if os.name == "nt":
            # Windows cannot create native links without extra privileges.
            # Emulate file links for install/ownership checks; Linux uses real
            # symlinks and exercises the actual filesystem behavior.
            links = {}
            real_resolve, real_is_link, real_unlink = Path.resolve, Path.is_symlink, Path.unlink
            def create_link(path, target, *args, **kwargs):
                shutil.copyfile(target, path)
                links[path] = Path(target)
            def resolve(path, *args, **kwargs):
                return real_resolve(links.get(path, path), *args, **kwargs)
            def is_link(path):
                return path in links or real_is_link(path)
            def unlink(path, *args, **kwargs):
                links.pop(path, None)
                return real_unlink(path, *args, **kwargs)
            for method, replacement in (("symlink_to", create_link), ("resolve", resolve),
                                        ("is_symlink", is_link), ("unlink", unlink)):
                patched = patch.object(Path, method, replacement)
                patched.start()
                self.addCleanup(patched.stop)
        self.config = self.base / "config"
        self.custom = self.config / "custom"
        self.custom.mkdir(parents=True)
        self.klipper = self.base / "klipper"
        self.extras = self.klipper / "klippy/extras"
        self.extras.mkdir(parents=True)
        methods = ("execute_toolhead_ai_waste_management", "execute_ai_waste_detection",
                   "nozzle_cam_power_on", "nozzle_cam_power_off", "ai_capture",
                   "cmd_LOAD_AI_SET_AI_CONTROL_PREFER")
        (self.extras / "load_ai.py").write_text("class AI:\n" + "".join(
            "    def %s(self): pass\n" % name for name in methods))
        self.system = self.base / "system"
        self.power = self.system / "usr/bin/nozzle_cam_power.sh"
        self.power.parent.mkdir(parents=True)
        (self.system / "etc/init.d").mkdir(parents=True)
        (self.system / "etc/init.d/board_init").write_text("START=20\n")
        self.service = self.system / "etc/init.d/klipper"
        self.service_text = ("#!/bin/sh /etc/rc.common\nSTART=55\nUSE_PROCD=1\n"
                             "DEPEND=fstab,mcu_update\n\nstart_service() {\n"
                             "    echo host-started\n}\n")
        self.service.write_bytes(self.service_text.encode("utf-8"))
        self.factory_text = ('#!/bin/sh\nUSB_P_EN3=162\n'
                             'echo 0 > /sys/class/gpio/gpio$USB_P_EN3/value\n'
                             'echo 1 > /sys/class/gpio/gpio$USB_P_EN3/value\n')
        self.power.write_text(self.factory_text)
        (self.custom / "main.cfg").write_bytes(b"[include overrides.cfg]\n# other settings\n")
        self.preferences = self.base / "preferences.json"
        self.original = {"ai_control": {"switch": 1, "wasteSwitch": 1,
                         "flowDetect": 1, "flowEmDetect": 1, "firstFloor": 1},
                         "delay_image": {"switch": 1}, "unknown": [1, 2]}
        self.preferences.write_text(json.dumps(self.original))

    def apply(self, mode):
        configure.configure(self.config, self.klipper, self.system, self.preferences, mode)

    def test_preferences_disable_only_three_camera_flags(self):
        self.assertTrue(disable_camera_preferences(str(self.preferences)))
        expected = json.loads(json.dumps(self.original))
        expected["ai_control"].update({key: 0 for key in CAMERA_FLAGS})
        self.assertEqual(json.loads(self.preferences.read_text()), expected)
        before = self.preferences.stat().st_mtime_ns
        self.assertFalse(disable_camera_preferences(str(self.preferences)))
        self.assertEqual(self.preferences.stat().st_mtime_ns, before)

    def test_unknown_preferences_refused_without_writes(self):
        self.preferences.write_text('{"ai_control":{"switch":1}}')
        with self.assertRaises(ValueError):
            self.apply("power")
        self.assertEqual(self.power.read_text(), self.factory_text)
        self.assertFalse((self.custom / "k2_nozzle_camera_guard.cfg").exists())

    def test_unknown_factory_ai_api_refused_without_writes(self):
        (self.extras / "load_ai.py").write_text("class Unknown: pass\n")
        with self.assertRaises(ValueError):
            self.apply("power")
        self.assertEqual(json.loads(self.preferences.read_text()), self.original)

    def test_wrong_boot_order_refused_without_writes(self):
        (self.system / "etc/init.d/klipper").write_text("START=52\n")
        with self.assertRaises(ValueError):
            self.apply("power")
        self.assertEqual(self.power.read_text(), self.factory_text)
        self.assertEqual(json.loads(self.preferences.read_text()), self.original)

    def test_ai_only_does_not_touch_power_and_refresh_preserves_mode(self):
        self.apply("ai-only")
        self.apply("refresh")
        self.assertEqual(self.power.read_text(), self.factory_text)
        self.assertFalse((self.system / "etc/init.d/k2-nozzle-usb").exists())
        self.assertIn("# usb_power_hold: 0", (self.custom / "k2_nozzle_camera_guard.cfg").read_text())

    def test_power_installs_early_boot_hook_and_refresh_preserves_mode(self):
        self.apply("power")
        self.apply("refresh")
        self.assertIn(configure.POWER_MARKER, self.power.read_text())
        self.assertEqual(Path(str(self.power) + ".k2-factory").read_text(), self.factory_text)
        boot = self.system / "etc/rc.d/S53k2-nozzle-usb"
        self.assertTrue(boot.is_symlink())
        self.assertIn("START=53", boot.read_text())
        self.assertIn("DEPEND=board_init", boot.read_text())
        self.assertIn("DEPEND=fstab,mcu_update,k2-nozzle-usb", self.service.read_text())
        self.assertIn(configure.PREFLIGHT, self.service.read_text())
        self.assertIn("# usb_power_hold: 1", (self.custom / "k2_nozzle_camera_guard.cfg").read_text())

    def test_power_script_modified_after_install_is_not_overwritten_on_refresh(self):
        self.apply("power")
        self.power.write_text("# new firmware power script\n")
        with self.assertRaises(ValueError):
            self.apply("refresh")
        self.assertEqual(self.power.read_text(), "# new firmware power script\n")

    def test_remove_restores_only_camera_flags_and_factory_script(self):
        self.apply("power")
        data = json.loads(self.preferences.read_text())
        data["ai_control"]["switch"] = 0
        data["unknown"].append(3)
        self.preferences.write_text(json.dumps(data))
        self.apply("remove")
        self.assertEqual(self.power.read_text(), self.factory_text)
        restored = json.loads(self.preferences.read_text())
        self.assertEqual(restored["ai_control"]["switch"], 0)
        self.assertEqual(restored["unknown"], [1, 2, 3])
        self.assertTrue(all(restored["ai_control"][key] == 1 for key in CAMERA_FLAGS))
        self.assertFalse((self.system / "etc/rc.d/S53k2-nozzle-usb").exists())
        self.assertFalse((self.custom / "k2_nozzle_camera_guard.cfg").exists())
        self.assertEqual(self.service.read_text(), self.service_text)
        self.apply("remove")  # Idempotent cleanup.

    def test_switch_to_ai_only_restores_power_management_without_power_command(self):
        self.apply("power")
        self.apply("ai-only")
        self.assertEqual(self.power.read_text(), self.factory_text)
        self.assertTrue((self.custom / "k2_nozzle_camera_guard.cfg").exists())
        self.assertEqual(self.service.read_text(), self.service_text)

    def test_unknown_service_layout_refused_before_any_writes(self):
        self.service.write_text("START=55\n# no recognizable dependencies or start\n")
        with self.assertRaises(ValueError):
            self.apply("power")
        self.assertEqual(self.power.read_text(), self.factory_text)
        self.assertEqual(json.loads(self.preferences.read_text()), self.original)

    def test_boot_patch_preserves_unrelated_edits_and_refuses_modified_managed_block(self):
        self.apply("power")
        changed = self.service.read_text() + "# operator addition\n"
        self.service.write_bytes(changed.encode("utf-8"))
        self.apply("refresh")
        self.assertEqual(self.service.read_text(), changed)
        self.apply("ai-only")
        self.assertEqual(self.service.read_text(), self.service_text + "# operator addition\n")
        self.apply("power")
        self.service.write_bytes(self.service.read_text().replace(
            "DEPEND=fstab,mcu_update,k2-nozzle-usb", "DEPEND=fstab,mcu_update,custom,k2-nozzle-usb").encode("utf-8"))
        before = self.service.read_text()
        with self.assertRaises(ValueError):
            self.apply("remove")
        self.assertEqual(self.service.read_text(), before)
        self.assertIn(configure.POWER_MARKER, self.power.read_text())

    @unittest.skipUnless(Path(BASH).exists(), "bash required")
    def test_startup_gate_waits_for_usb_and_blocks_host_on_missing_rail(self):
        self.apply("power")
        hook = self.base / "hook.sh"
        hook.write_bytes((HERE / "nozzle-usb.init").read_text().encode("utf-8"))
        gpio = self.base / "gpio"
        devices = self.base / "usb"
        device = devices / "1-1.2.4"
        device.mkdir(parents=True)
        (device / "idVendor").write_text("1d50\n")
        (device / "idProduct").write_text("614e\n")
        power = self.base / "power.sh"
        power.write_bytes(b'#!/bin/sh\n[ -f "$K2_NOZZLE_GPIO_VALUE" ] || exit 1\n'
                         b'printf 0 > "$K2_NOZZLE_GPIO_VALUE"\n')
        gate = self.base / "gate.sh"
        gate.write_bytes(b'#!/bin/sh\n. "$K2_TEST_HOOK"\nstart\n')
        service = self.base / "service.sh"
        service.write_bytes(self.service.read_text().replace(
            "/etc/init.d/k2-nozzle-usb", gate.as_posix()).encode("utf-8"))
        subprocess.run([BASH, "-c", 'chmod +x "$1" "$2"', "test", power.as_posix(),
                        gate.as_posix()], check=True)
        env = dict(os.environ, K2_NOZZLE_GPIO_VALUE=gpio.as_posix(),
                   K2_NOZZLE_POWER_SCRIPT=power.as_posix(), K2_NOZZLE_USB_DEVICES=devices.as_posix(),
                   K2_TEST_HOOK=hook.as_posix(), K2_TEST_SERVICE=service.as_posix())
        command = '. "$K2_TEST_SERVICE"; start_service'
        failed = subprocess.run([BASH, "-c", command], env=env, capture_output=True)
        self.assertNotEqual(failed.returncode, 0)
        self.assertNotIn(b"host-started", failed.stdout)
        # Factory GPIO initialization completes; only then can the host start.
        gpio.write_text("1\n")
        good = subprocess.run([BASH, "-c", command], env=env, capture_output=True)
        self.assertEqual(good.returncode, 0, good.stderr)
        self.assertEqual(gpio.read_text(), "0")
        self.assertIn(b"runtime device detected", good.stdout)
        self.assertIn(b"host-started", good.stdout)
        # Simulate the added hub enumerating after power-on, not immediately.
        (device / "idProduct").unlink()
        process = subprocess.Popen([BASH, "-c", command], env=env,
                                   stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        import time
        time.sleep(0.2)
        (device / "idProduct").write_text("614e\n")
        output, errors = process.communicate(timeout=5)
        self.assertEqual(process.returncode, 0, errors)
        self.assertIn(b"host-started", output)
        # A device that never enumerates must return failure, not launch host.
        (device / "idProduct").unlink()
        gate.write_bytes(b'#!/bin/sh\nsleep() { return 0; }\n. "$K2_TEST_HOOK"\nstart\n')
        missing = subprocess.run([BASH, "-c", command], env=env, capture_output=True, timeout=5)
        self.assertNotEqual(missing.returncode, 0)
        self.assertIn(b"Klipper start blocked", missing.stderr)
        self.assertNotIn(b"host-started", missing.stdout)

    @unittest.skipUnless(Path(BASH).exists(), "bash required")
    def test_shell_refresh_and_ota_wiring_choices(self):
        repo = self.base / "repo"
        directory = repo / "installer/extras/nozzle-usb-cartographer"
        directory.mkdir(parents=True)
        script = directory / "install.sh"
        script.write_bytes((HERE / "install.sh").read_text().encode("utf-8"))
        helpers = repo / "scripts"
        helpers.mkdir()
        (helpers / "stock_nozzle_camera.sh").write_bytes(
            b'stock_nozzle_camera_is_jimmyv() { return 0; }\n'
            b'stock_nozzle_camera_require_idle() { return 0; }\n'
            b'stock_nozzle_camera_present() { return 1; }\n')
        events = self.base / "events"
        (helpers / "klippy_code_restart.sh").write_bytes(
            b'printf "restart\\n" >> "$K2_TEST_EVENTS"\n')
        python = self.base / "python.sh"
        python.write_bytes(b'#!/bin/sh\nprintf "configure:%s\\n" "$2" >> "$K2_TEST_EVENTS"\n'
                          b'case "$2" in ai-only) hold=0 ;; power) hold=1 ;; refresh) exit 0 ;; esac\n'
                          b'echo "# usb_power_hold: $hold" > "$PRINTER_CFG_DIR/custom/k2_nozzle_camera_guard.cfg"\n')
        hook = self.system / "etc/init.d/k2-nozzle-usb"
        hook.write_bytes(b'#!/bin/sh\nprintf "power:%s\\n" "$1" >> "$K2_TEST_EVENTS"\n')
        (self.custom / "k2_nozzle_camera_guard.cfg").write_bytes(b"# usb_power_hold: 1\n")
        subprocess.run([BASH, "-c", 'chmod +x "$1" "$2"', "test", python.as_posix(), hook.as_posix()], check=True)
        env = dict(os.environ, K2_PYTHON=python.as_posix(), K2_SYSTEM_ROOT=self.system.as_posix(),
                   PRINTER_CFG_DIR=self.config.as_posix(), K2_TEST_EVENTS=events.as_posix())
        result = subprocess.run([BASH, script.as_posix(), "--refresh"], env=env, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(events.read_text().splitlines(), ["configure:refresh", "power:start", "restart"])

        for answer, mode in ((b"1\n", "ai-only"), (b"2\ny\n", "power"),
                             (b"0\n", None), (b"2\nn\n", None), (b"3\n", None)):
            with self.subTest(answer=answer):
                events.unlink(missing_ok=True)
                result = subprocess.run([BASH, script.as_posix(), "--ota-repair"], input=answer,
                                        env=env, capture_output=True)
                self.assertNotIn(b"Remove protection", result.stdout)
                self.assertEqual(result.returncode, 0 if mode else 2, result.stderr)
                if mode:
                    expected = ["configure:" + mode] + (["power:start"] if mode == "power" else []) + ["restart"]
                    self.assertEqual(events.read_text().splitlines(), expected)
                else:
                    self.assertFalse(events.exists())

        env['MIGRATION_STATE_DIR'] = self.base.as_posix()
        baseline = self.base / 'verified-setup'
        (self.config / 'printer.cfg').write_text('[prtouch_v3]\n')
        for previous, answer, expected in ((False, b'y\n', 1), (True, b'n\n', 2), (True, b'y\n', 0)):
            events.unlink(missing_ok=True)
            baseline.write_text('model=K2 Plus\nsetup=stock-probe\n' +
                                ('option=nozzle-usb-cartographer\n' if previous else ''))
            result = subprocess.run([BASH, script.as_posix(), '--restore-stock-ai'], input=answer,
                                    env=env, capture_output=True)
            self.assertEqual(result.returncode, expected, result.stderr)
            if expected:
                self.assertFalse(events.exists())
            else:
                self.assertEqual(events.read_text().splitlines(), ['configure:ai-only', 'restart'])

    @unittest.skipUnless(Path(BASH).exists(), "bash required")
    def test_completed_v1_still_offers_boot_fix_and_old_hook_is_not_current(self):
        self.apply("power")
        root = HERE.parents[2]
        state = self.base / "state"
        state.mkdir()
        (state / "initialized").touch()
        (state / "completed-migrations").write_text("nozzle-usb-cartographer-protection-v1\n")
        env = dict(os.environ, PRINTER_CFG_DIR=self.config.as_posix(),
                   KLIPPER_DIR=self.klipper.as_posix(), K2_SYSTEM_ROOT=self.system.as_posix(),
                   INSTALLER_DIR=root.as_posix(), MIGRATION_STATE_DIR=state.as_posix())
        command = ('. "$INSTALLER_DIR/installer/detect/features.sh"; '
                   '. "$INSTALLER_DIR/installer/migrations/catalog.sh"; '
                   '. "$INSTALLER_DIR/installer/menus/update.sh"; migration_pending_components')
        pending = subprocess.run([BASH, "-c", command], env=env, capture_output=True)
        self.assertEqual(pending.returncode, 0, pending.stderr)
        self.assertIn(b"nozzle-usb-cartographer", pending.stdout)
        current = '. "$INSTALLER_DIR/installer/detect/features.sh"; is_nozzle_usb_cartographer'
        self.assertEqual(subprocess.run([BASH, "-c", current], env=env).returncode, 0)
        self.service.write_bytes(self.service_text.encode("utf-8"))
        self.assertEqual(subprocess.run([BASH, "-c", current], env=env).returncode, 1)

    @unittest.skipUnless(Path(BASH).exists(), "bash required")
    def test_power_off_is_mapped_to_power_on(self):
        script = self.base / "wrapper.sh"
        script.write_bytes((HERE / "nozzle-power.sh").read_text().encode("utf-8"))
        factory = self.base / "factory.sh"
        # MSYS shell scripts use explicit chmod; never touch real sysfs.
        factory.write_bytes(b'#!/bin/sh\nprintf "%s" "$1"\n')
        subprocess.run([BASH, "-c", 'chmod +x "$1"', "test", factory.as_posix()], check=True)
        for request in ("on", "off"):
            result = subprocess.run([BASH, script.as_posix(), request], capture_output=True,
                                    env=dict(os.environ, K2_FACTORY_NOZZLE_POWER=factory.as_posix()))
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout, b"on")

    def test_runtime_clamps_waste_switch_but_preserves_general_ai(self):
        ai = Mock()
        ai.ai_switch = 0
        ai.ai_waste_switch = 1
        ai.cx_ai_engine_status = {}
        def original(gcmd):
            ai.ai_switch = gcmd.get_int("SWITCH", default=ai.ai_switch)
            ai.ai_waste_switch = gcmd.get_int("WASTE_SWITCH", default=ai.ai_waste_switch)
        ai.cmd_LOAD_AI_SET_AI_CONTROL_PREFER = original
        gcode = Mock()
        printer = Mock()
        printer.lookup_object.side_effect = lambda name, *args: {"gcode": gcode, "load_ai": ai}[name]
        config = Mock()
        config.get_printer.return_value = printer
        config.get.return_value = str(self.preferences)
        guard = K2NozzleCameraGuard(config)
        guard.connect()
        command = Mock()
        command.get_int.side_effect = lambda name, *args, **kwargs: 1
        ai.cmd_LOAD_AI_SET_AI_CONTROL_PREFER(command)
        self.assertEqual(ai.ai_switch, 1)
        self.assertEqual(ai.ai_waste_switch, 0)
        self.assertEqual(ai.cx_ai_engine_status["ai_waste_switch"], 0)
        ai.cmd_LOAD_AI_GET_STATUS(command)
        self.assertEqual(json.loads(command.respond_info.call_args.args[0]),
                         {"ai_switch": 1, "ai_waste_switch": 0})
        self.assertEqual(ai.ai_switch, 1)
        self.assertIsNone(ai.execute_toolhead_ai_waste_management())
        self.assertIsNone(ai.execute_ai_waste_detection())
        self.assertIsNone(ai.nozzle_cam_power_off())
        self.assertTrue(guard.active)
        registered = [call.args[0] for call in gcode.register_command.call_args_list]
        self.assertIn("LOAD_AI_T_CMD_TEST", registered)
        self.assertIn("LOAD_AI_DEAL", registered)

    @unittest.skipUnless(Path(BASH).exists(), "bash required")
    def test_shell_cancellation_and_busy_printer_make_no_changes(self):
        script_dir = self.base / "repo/installer/extras/nozzle-usb-cartographer"
        script_dir.mkdir(parents=True)
        script = script_dir / "install.sh"
        script.write_bytes((HERE / "install.sh").read_text().encode("utf-8"))
        helpers = self.base / "repo/scripts"
        helpers.mkdir()
        (helpers / "stock_nozzle_camera.sh").write_bytes(
            b'stock_nozzle_camera_is_jimmyv() { return 0; }\n'
            b'stock_nozzle_camera_require_idle() { return 1; }\n')
        cancelled = subprocess.run([BASH, script.as_posix()], input=b"2\nn\n", capture_output=True)
        self.assertEqual(cancelled.returncode, 2)
        busy = subprocess.run([BASH, script.as_posix(), "--power"], capture_output=True)
        self.assertEqual(busy.returncode, 1)
        self.assertIn(b"confirmed idle", busy.stderr)
        self.assertEqual(self.power.read_text(), self.factory_text)

    @unittest.skipUnless(Path(BASH).exists(), "bash required")
    def test_detector_and_migration_do_not_offer_feature_to_uninstalled_users(self):
        root = HERE.parents[2]
        env = dict(os.environ, PRINTER_CFG_DIR=self.config.as_posix(),
                   KLIPPER_DIR=self.klipper.as_posix(), K2_SYSTEM_ROOT=self.system.as_posix(),
                   INSTALLER_DIR=root.as_posix(), MIGRATION_STATE_DIR=(self.base / "state").as_posix())
        command = '. "$INSTALLER_DIR/installer/detect/features.sh"; . "$INSTALLER_DIR/installer/menus/update.sh"; migration_component_applicable nozzle-usb-cartographer'
        result = subprocess.run([BASH, "-c", command], env=env, capture_output=True)
        self.assertEqual(result.returncode, 1)
        self.apply("ai-only")
        result = subprocess.run([BASH, "-c", command], env=env, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        (self.custom / "k2_nozzle_camera_guard.cfg").write_bytes((configure.MARKER + "\n# usb_power_hold: 1\n").encode("utf-8"))
        detector = '. "$INSTALLER_DIR/installer/detect/features.sh"; is_nozzle_usb_cartographer'
        result = subprocess.run([BASH, "-c", detector], env=env, capture_output=True)
        self.assertEqual(result.returncode, 1)  # Config alone is not rail protection.


if __name__ == "__main__":
    unittest.main()
