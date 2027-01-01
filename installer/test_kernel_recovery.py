"""Synthetic boot, Moonraker and reset sequences. No device or network access."""
import contextlib
import io
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import kernel_recovery as recovery
import kernel_slots as slots


FAULT = """{"code":"key798", "msg":"Motor connection failed, exceeding maximum retry count", "values":['e']}"""
OLD = '00000000-0000-0000-0000-000000000001'


def status(state='shutdown', ready=False, message=FAULT):
    return {'status': {
        'webhooks': {'state': state, 'state_message': message},
        'motor_control': {'motor_ready': ready},
        'print_stats': {'state': 'standby'}, 'pause_resume': {'is_paused': False},
        'virtual_sdcard': {'is_active': False}, 'toolhead': {'homed_axes': ''},
        'idle_timeout': {'state': 'Ready'}, 'extruder': {'target': 0.0},
        'heater_bed': {'target': 0}, 'heater_generic chamber_heater': {'target': 0.0},
        'mcu cartographer': {'mcu_version': 'CARTOGRAPHER v4 6.2.0'}, 'probe': {'z_offset': 0.0},
    }}


def inventory(*ids):
    return {'connected': True, 'slots': [{'box_id': 0, 'external': True}] +
            [{'box_id': i, 'external': False} for i in ids]}


HISTORY = {'gcode_store': [{'type': 'response', 'message': '!! ' + FAULT}]}


class SwitchRecoveryTests(unittest.TestCase):
    def setUp(self):
        stack = contextlib.ExitStack()
        self.addCleanup(stack.close)
        self.output = stack.enter_context(contextlib.redirect_stdout(io.StringIO()))
        self.tmp = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        self.boot_id = self.tmp / 'boot-id'
        self.boot_id.write_text(OLD[:-1] + '2')
        stack.enter_context(patch.object(recovery, 'BOOT_ID', self.boot_id))
        stack.enter_context(patch.object(recovery, 'HOOK', self.tmp / 'S99test'))
        stack.enter_context(patch.object(slots, 'check_layout'))
        self.boot = stack.enter_context(patch.object(slots, 'state', return_value=('B', 'B', slots.STOCK_182)))
        self.api = stack.enter_context(patch.object(recovery, 'get'))
        self.reset = stack.enter_context(patch.object(recovery.subprocess, 'run'))
        self.clock = stack.enter_context(patch.object(recovery.time, 'monotonic', return_value=60))
        stack.enter_context(patch.object(recovery.time, 'sleep'))

    def observe(self, *responses):
        self.api.side_effect = responses
        recovery.monitor(OLD, 'B', slots.STOCK_182, [1, 2])

    def test_rc2_shutdown_then_staggered_cfs_return(self):
        self.observe(OSError(), status('startup'), status('ready'), status(), HISTORY, status(),
                     status('ready', True), inventory(1), status('ready', True), inventory(1, 2))
        self.reset.assert_called_once()
        self.assertEqual(self.reset.call_args.args[0][-1], '--switch-recovery')
        self.assertIn('Recovered.', self.output.getvalue())

    def test_healthy_boot_waits_for_motors_without_checking_restart_conditions(self):
        pending = status('ready', False, 'Printer is ready')
        pending['status']['idle_timeout']['state'] = 'Printing'
        ready = status('ready', True, 'Printer is ready')
        ready['status']['idle_timeout']['state'] = 'Printing'
        with patch.object(recovery, 'quiet') as quiet:
            self.observe(status('startup'), pending, ready)
            quiet.assert_not_called()
        self.assertEqual(self.api.call_count, 3)
        self.assertIn('All motors ready. No firmware restart required.', self.output.getvalue())
        self.reset.assert_not_called()

    def test_transient_busy_discovery_does_not_hide_later_extruder_shutdown(self):
        pending = status('ready', False, 'Printer is ready')
        pending['status']['idle_timeout']['state'] = 'Printing'
        with patch.object(recovery, 'quiet', wraps=recovery.quiet) as quiet:
            self.observe(pending, status(), HISTORY, status(), status('ready', True), inventory(1, 2))
            self.assertEqual(quiet.call_count, 2)
        self.reset.assert_called_once()

    def test_unrelated_faults_skip_restart_checks(self):
        for msg in (FAULT.replace('798', '298'), FAULT.replace("'e'", "'x'"),
                    FAULT.replace("'e'", "'e','y'"), FAULT.replace('failed', 'lost')):
            with patch.object(recovery, 'quiet') as quiet:
                self.observe(status(message=msg))
                quiet.assert_not_called()
        self.assertNotIn('All motors ready.', self.output.getvalue())
        self.reset.assert_not_called()

    def test_cleared_fault_and_manual_restart_never_reset(self):
        self.observe(status(), HISTORY, status('ready', True))
        self.observe(status(), {'gcode_store': [{'type': 'command', 'message': 'FIRMWARE_RESTART'}]})
        self.reset.assert_not_called()

    def test_unsafe_or_unknown_state_blocks_first_and_final_check(self):
        for name, key, value in (
                ('extruder', 'target', 150), ('heater_bed', 'target', 60),
                ('heater_generic chamber_heater', 'target', 1), ('extruder', 'target', None),
                ('print_stats', 'state', 'printing'), ('pause_resume', 'is_paused', True),
                ('virtual_sdcard', 'is_active', True), ('toolhead', 'homed_axes', 'xyz'),
                ('idle_timeout', 'state', 'Printing'), ('motor_control', 'motor_ready', True)):
            changed = status()
            changed['status'][name][key] = value
            with self.subTest(name=name):
                self.observe(changed)
                self.observe(status(), HISTORY, changed)
        with self.assertRaises(OSError):
            self.observe(status(), HISTORY, OSError())
        self.reset.assert_not_called()

    def test_wrong_boot_expired_window_and_changed_slot_stop(self):
        self.boot_id.write_text(OLD)
        with self.assertRaises(RuntimeError):
            self.observe()
        self.boot_id.write_text(OLD[:-1] + '2')
        for boot in [('A', 'A', slots.STOCK_182), ('B', 'A', slots.STOCK_182), ('B', 'B', slots.DUAL)]:
            self.boot.return_value = boot
            with self.assertRaises(RuntimeError):
                self.observe()
        self.boot.return_value = ('B', 'B', slots.STOCK_182)
        self.clock.side_effect = [50, 60, 180]
        self.observe(OSError())
        self.boot.side_effect = [self.boot.return_value, ('B', 'A', slots.STOCK_182)]
        self.clock.side_effect = None
        with self.assertRaises(RuntimeError):
            self.observe(status())
        self.reset.assert_not_called()

    def test_failed_recovery_or_missing_hardware_never_retries(self):
        self.reset.side_effect = subprocess.CalledProcessError(1, 'reset')
        with self.assertRaises(subprocess.CalledProcessError):
            self.observe(status(), HISTORY, status())
        self.reset.assert_called_once()
        self.reset.side_effect = None
        missing = status('ready', True)
        missing['status']['probe']['z_offset'] = None
        for sequence in ([status()], [missing], [status('ready', True), inventory(1)] * 10):
            self.reset.reset_mock()
            with self.assertRaises(RuntimeError):
                self.observe(status(), HISTORY, status(), *sequence)
            self.reset.assert_called_once()
        self.assertNotIn('Recovered.', self.output.getvalue())

    def test_cfs_baseline_and_missing_bridge(self):
        self.api.side_effect = [inventory(2, 1, 1), inventory(), OSError(), {'connected': False}]
        self.assertEqual(recovery.before_switch(), [1, 2])
        self.assertEqual(recovery.before_switch(), [])
        self.assertIsNone(recovery.before_switch())
        self.assertIsNone(recovery.before_switch())


class BootHookTests(unittest.TestCase):
    def setUp(self):
        stack = contextlib.ExitStack()
        self.addCleanup(stack.close)
        self.root = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        self.hook = self.root / 'S99test'
        self.log = self.root / 'log'
        self.worker = self.root / 'installer' / 'kernel_recovery.py'
        self.worker.parent.mkdir()
        self.history = self.root / 'printer_data/logs/k2-installer.log'
        for name in ['lib/common.sh', 'menus/main.sh']:
            fixture = self.worker.parent / name
            fixture.parent.mkdir()
            fixture.write_bytes((Path(__file__).parent / name).read_bytes())
        (self.worker.parent / 'detect').mkdir()
        (self.worker.parent / 'detect/printer_fw.sh').write_text('detect_printer_fw() { echo 1.1.8.2; }\n')
        boot = self.root / 'boot-id'
        boot.write_text(OLD)
        for key, value in [('BOOT_ID', boot), ('HOOK', self.hook), ('ROOT', self.root), ('LOG', self.log)]:
            stack.enter_context(patch.object(recovery, key, value))
        recovery.arm('B', slots.STOCK_182, [1, 2])

    def boot(self, uptime, mount, on_sleep="echo '180.00 0' >| uptime"):
        # Run the generated shell with synthetic proc/sys files and a tiny
        # Python worker. Advance boot time deterministically between polls.
        for name, data in [('uptime', uptime), ('mountinfo', mount), ('dev', '259:6')]:
            (self.root / name).write_text(data + '\n')
        script = self.hook.read_text().replace('/proc/uptime', 'uptime')
        script = script.replace('/proc/self/mountinfo', 'mountinfo')
        script = script.replace('/sys/class/block/mmcblk0p14/dev', 'dev')
        script = script.replace('sleep 1 || break', on_sleep)
        # Wait for the background observer in the test shell only.
        self.hook.write_text(script.replace('2>&1 &\nexit 0', '2>&1 &\nwait\nexit 0'))
        subprocess.run(['sh', str(self.hook), 'boot'], cwd=self.root, check=True, timeout=3,
                       env=dict(os.environ, PRINTER_CFG_DIR=str(self.root / 'printer_data/config')))
        self.assertFalse(self.hook.exists())
        return self.log.read_text()

    def test_trial_hook_binds_settings_without_motor_restart(self):
        recovery.disarm()
        for digest in ('0' * 63, '0' * 64 + '; reboot'):
            with self.assertRaises(ValueError):
                recovery.arm('B', slots.DUAL, [], trial=digest)
        recovery.arm('B', slots.DUAL, [], trial='a' * 64)
        self.worker.write_bytes(Path(recovery.__file__).read_bytes())
        (self.worker.parent / 'kernel_slots.py').write_text(
            "def finish_trial(*args):\n    print('cleanup', *args)\n")
        log = self.boot('9.00 0', '30 25 259:6 / /mnt/UDISK rw')
        self.assertIn('cleanup ' + OLD + ' B ' + slots.DUAL + ' ' + 'a' * 64, log)
        self.assertIn('exit code 0', self.history.read_text())

    def test_hook_consumed_once_even_if_worker_missing(self):
        with self.assertRaises(FileExistsError):
            recovery.arm('A', slots.DUAL, [])
        subprocess.run(['sh', str(self.hook), 'stop'], check=True)
        self.assertTrue(self.hook.exists())
        log = self.boot('179.00 0', '30 25 259:6 / /mnt/UDISK rw')
        self.assertIn('No restart.', log)
        self.assertIn('kernel recovery file unavailable', self.history.read_text())
        self.assertIn('exit code 1', self.history.read_text())
        recovery.arm('A', slots.DUAL, [])
        recovery.disarm()
        self.assertFalse(self.hook.exists())

    def test_delayed_mount_then_worker_appears(self):
        (self.root / 'worker').write_text("import sys\nprint('Worker ran', *sys.argv[1:])\n")
        log = self.boot('8.00 0', '', """
        case "$up" in
            8.00) echo '30 25 259:6 / /mnt/UDISK rw' >> mountinfo
                  echo '11.00 0' >| uptime ;;
            11.00) mv worker installer/kernel_recovery.py
                   echo '12.00 0' >| uptime ;;
            *) exit 1 ;;
        esac""")
        self.assertIn('UDISK ready at 12.00', log)
        self.assertIn('Worker ran ' + OLD + ' B ' + slots.STOCK_182 + ' 12', log)
        history = self.history.read_text()
        self.assertIn('kernel-switch-recovery | firmware 1.1.8.2', history)
        self.assertIn('Selected slot B', history)
        self.assertEqual(history.count('Worker ran'), 1)
        self.assertIn('exit code 0', history)
        self.log.unlink()
        self.assertIn('UDISK ready at 12.00', self.history.read_text())

    def test_worker_failure_archived_once_after_rotation(self):
        self.worker.write_text("print('Worker ran and stopped')\nraise SystemExit(7)\n")
        self.history.parent.mkdir(parents=True)
        self.history.write_bytes(b'x' * 1048576)
        self.boot('10.0 0', '30 25 259:6 / /mnt/UDISK rw')
        self.assertEqual(self.history.with_suffix('.log.1').stat().st_size, 1048576)
        self.assertEqual(self.history.read_text().count('Worker ran and stopped'), 1)
        self.assertIn('exit code 7', self.history.read_text())
        self.assertNotIn('file unavailable', self.log.read_text())

    def test_wrong_mount_never_launches_worker(self):
        self.worker.write_text("print('Worker ran')\n")
        log = self.boot('179.99 0', '30 25 259:5 / /mnt/UDISK rw')
        self.assertIn('No restart.', log)
        self.assertNotIn('Worker ran', log)
        self.assertFalse(self.history.exists())
