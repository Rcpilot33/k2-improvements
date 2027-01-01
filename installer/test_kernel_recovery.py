"""Synthetic boot, Moonraker and reset sequences. No device or network access."""
import contextlib
import io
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

    def test_healthy_boot_and_unrelated_faults_never_reset(self):
        self.observe(status('ready', True))
        for msg in (FAULT.replace('798', '298'), FAULT.replace("'e'", "'x'"),
                    FAULT.replace("'e'", "'e','y'"), FAULT.replace('failed', 'lost')):
            self.observe(status(message=msg))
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
    def test_hook_consumed_once_even_if_worker_fails(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            hook = root / 'S99test'
            boot = root / 'boot-id'
            boot.write_text(OLD)
            with patch.object(recovery, 'BOOT_ID', boot), patch.object(recovery, 'HOOK', hook), \
                    patch.object(recovery, 'ROOT', root), patch.object(recovery, 'LOG', root / 'log'):
                recovery.arm('B', slots.STOCK_182, [1, 2])
                with self.assertRaises(FileExistsError):
                    recovery.arm('A', slots.DUAL, [])
                self.assertIn(OLD + ' B ' + slots.STOCK_182 + ' 12', hook.read_text())
                subprocess.run(['sh', str(hook), 'stop'], check=True)
                self.assertTrue(hook.exists())
                subprocess.run(['sh', str(hook), 'boot'], check=True)
                self.assertFalse(hook.exists())
                recovery.arm('A', slots.DUAL, [])
                recovery.disarm()
                self.assertFalse(hook.exists())
