"""Synthetic boot records only. Never run a vendor writer or use a real device."""
import contextlib
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch
import zlib

import kernel_slots as k
import probe_environment as checks
import kernel_install as writer

ROOT = Path(__file__).resolve().parents[1]
VENDOR_SAVE = k.vendor_save
REAL_GUARD = k.guard


def record(generation, values):
    body = b'\0'.join(a + b'=' + b for a, b in values.items()).ljust(k.ENV_SIZE - 5, b'\0')
    return (zlib.crc32(body).to_bytes(4, 'little') + bytes([generation]) + body).ljust(1048576, b'x')


class SlotTests(unittest.TestCase):
    def setUp(self):
        self.values = k.select({b'unrelated': b'preserve=this'}, 'A', True)
        canonical = b'\0'.join(sorted(a + b'=' + b for a, b in self.values.items()))
        self.mock('BASELINE', hashlib.sha256(canonical).hexdigest())
        self.a = self.values.copy()
        self.a[b'boot_fastboot'] = k.TRIAL
        self.b = k.select(self.a, 'B', False)
        self.data = record(165, self.b), record(166, self.a)
        self.info = ('A', 'A', k.STOCK)
        self.link = k.BRIDGE
        self.calls = []
        self.mock('state', side_effect=lambda: self.info)
        self.mock('check_layout')
        self.launcher = self.mock('check_launcher')
        self.mock('guard', side_effect=self.guard)
        self.mock('pair', side_effect=lambda: self.data)
        self.mock('relink', side_effect=self.relink)
        self.writer = self.mock('vendor_save', side_effect=self.write)
        self.hashes = self.mock('digest', side_effect=lambda p: next(
            (v for n, v in k.PARTITIONS.items() if k.part(n) == p), k.LOCAL_OTA))
        self.console = io.StringIO()
        self.stack = contextlib.ExitStack()
        self.addCleanup(self.stack.close)
        self.stack.enter_context(contextlib.redirect_stdout(self.console))
        self.stack.enter_context(patch.object(os, 'readlink', side_effect=lambda _: str(self.link)))
        self.prompt = self.stack.enter_context(patch('builtins.input', return_value=''))
        self.reboot = self.stack.enter_context(patch.object(k.subprocess, 'run'))
        self.recovery = self.mock('kernel_recovery')
        self.stack.enter_context(patch.object(checks, 'urlopen', side_effect=lambda url, timeout:
            io.BytesIO(json.dumps({'result': self.recovery.get(url)}).encode())))
        self.recovery.before_switch.return_value = [1, 2]

    def mock(self, name, *args, **kwargs):
        m = patch.object(k, name, *args, **kwargs)
        self.addCleanup(m.stop)
        mock = m.start()
        if hasattr(checks, name):
            shared = patch.object(checks, name, mock)
            self.addCleanup(shared.stop)
            shared.start()
        return mock

    def guard(self, info, link, *, allow_homed=False):
        self.assertEqual(info, self.info)
        self.assertEqual(link, self.link)
        return self.data

    def relink(self, old, new):
        self.assertEqual(self.link, old)
        self.link = new

    def write(self, before, i, desired, prepare, recheck):
        self.assertEqual(recheck(), before)
        after = list(before)
        after[1-i] = record((before[i][4] + 1) % 256, desired)
        self.data = tuple(after)
        k.check_change(before, self.data, i, desired)
        if b'unrelated' in desired:
            self.assertEqual(desired[b'unrelated'], b'preserve=this')
        slot = k.saved(desired[b'boot_partition'], desired[b'root_partition'])
        self.info = self.info[0], slot, self.info[2]
        self.calls.append((slot, prepare))
        return self.data

    def factory_setup(self):
        self.data = record(165, k.select(self.values, 'B', True)), record(166, self.values)
        self.rtc = self.mock('RTC')
        self.rtc.read_text.return_value = '0x0\n'
        self.recovery.get.return_value = {'status': {'probe': {}, 'configfile': {'config': {'prtouch_v3': {}}}}}

    def trial_setup(self):
        self.factory_setup()
        self.prompt.return_value = 'TRIAL B'
        self.stack.enter_context(patch.object(os, 'sync'))
        self.rtc.read_text.return_value = '0x5f\n'
        self.recovery.WINDOW = 180
        self.recovery.BOOT_ID.read_text.return_value = 'new'
        self.stack.enter_context(patch.object(k.time, 'monotonic', return_value=12))

    def test_trial_preserves_stock_even_if_custom_never_starts(self):
        self.trial_setup()
        k.run('trial-available', '1.1.8.0')
        self.writer.assert_not_called()
        k.run('trial', '1.1.8.0')
        self.assertEqual(self.link, k.ROUTE)
        self.assertEqual(self.calls, [('A', True)])
        i, records = k.inspect_pair(self.data, 'A')
        self.assertEqual(records[1-i], self.values)
        self.assertEqual(records[i], {**self.values, b'boot_fastboot': k.TRIAL_HANDLERS['B']})
        self.assertIn(b'bootB;setenv root_partition rootfsB;setenv mmc_root /dev/mmcblk0p7 rootwait',
                      records[i][b'boot_fastboot'])
        self.rtc.write_text.assert_called_once_with('bootloader\n')
        self.reboot.assert_called_once_with(['/sbin/reboot'], check=True, timeout=10)
        fingerprint = k.trial_digest(self.data)
        self.recovery.arm.assert_called_once_with('B', k.CUSTOM, [], trial=fingerprint)
        k.run('summary', '1.1.8.0')
        self.assertIn('RTC request pending', self.console.getvalue())
        self.assertNotIn('Next boot', self.console.getvalue())
        # No Linux startup in custom. The next normal boot is already stock.
        self.rtc.read_text.return_value = '0x0\n'
        k.finish_trial('old', 'B', k.CUSTOM, fingerprint)
        self.assertTrue(k.prepared(k.inspect_pair(self.data, 'A')[1], 'A'))
        self.assertEqual(self.calls, [('A', True)] * 3)

    def test_pr_touch_one_boot_from_stock_b_and_verify_without_reselecting(self):
        self.trial_setup()
        images = self.setup_182('B')
        images[4], images[6] = writer.DUAL_PADDED, images[7]
        self.link = None
        k.run('verify', '1.1.8.2', 'stock')
        self.prompt.return_value = 'TRIAL A'
        k.run('trial', '1.1.8.2', 'stock')
        self.assertIsNone(self.link)
        self.launcher.assert_not_called()
        i, records = k.inspect_pair(self.data, 'B')
        self.assertIn(b'bootA;setenv root_partition rootfsA;setenv mmc_root /dev/mmcblk0p6 rootwait',
                      records[i][b'boot_fastboot'])
        self.assertEqual(records[1-i][b'boot_fastboot'], b'fastboot')
        self.info = 'A', 'B', k.DUAL
        self.rtc.read_text.return_value = '0x0\n'
        with patch.object(Path, 'read_text', return_value='root=/dev/mmcblk0p6 k2_kernel_trial=1'):
            k.finish_trial('old', 'A', k.DUAL, k.trial_digest(self.data))
            k.run('summary', '1.1.8.2', 'stock')
            k.run('verify', '1.1.8.2', 'stock')
            for action in ['trial-available', 'trial', 'switch', 'A', 'B', 'install', 'prepare']:
                with self.assertRaises(RuntimeError):
                    k.run(action, '1.1.8.2', 'stock')
        self.assertIn('One-time custom boot', self.console.getvalue())
        self.assertTrue(k.prepared(k.inspect_pair(self.data, 'B')[1], 'B'))
        self.assertEqual(self.calls, [('B', True)] * 3)
        self.reboot.assert_called_once()

    def test_trial_cancel_mixed_or_changed_guard_never_arms(self):
        self.trial_setup()
        for answer in ('', 'y', 'TRIAL A'):
            self.prompt.return_value = answer
            k.run('trial', '1.1.8.0')
        self.prompt.return_value = 'TRIAL B'
        with patch.dict(k.PARTITIONS, {5: writer.DUAL_PADDED, 7: k.STOCK_PAIRS['1.1.8.2'][1]}), \
                self.assertRaisesRegex(RuntimeError, 'Different firmware'):
            k.run('trial', '1.1.8.0')
        with patch.object(k, 'guard', side_effect=[self.data, RuntimeError('busy')]), \
                self.assertRaisesRegex(RuntimeError, 'busy'):
            k.run('trial', '1.1.8.0')
        self.assertEqual(self.link, k.BRIDGE)
        self.writer.assert_not_called()
        self.rtc.write_text.assert_not_called()
        self.reboot.assert_not_called()

    def test_trial_rechecks_eligibility_and_blocks_invalid_handlers(self):
        self.trial_setup()
        for action in ['trial-available', 'trial']:
            for info in [('A', 'B', k.STOCK), ('B', 'B', k.CUSTOM), ('A', 'A', k.STOCK_182)]:
                self.info = info
                with self.assertRaises(RuntimeError):
                    k.run(action, '1.1.8.0')
            self.info = 'A', 'A', k.STOCK
            for other in (k.PARTITIONS[4], writer.PREVIOUS, 'unknown'):
                with patch.dict(k.PARTITIONS, {5: other}), self.assertRaises(RuntimeError):
                    k.run(action, '1.1.8.0')
            with patch.object(os.path, 'lexists', return_value=True), self.assertRaises(RuntimeError):
                k.run(action, '1.1.8.0')
        for handler in (k.TRIAL_HANDLERS['A'], k.TRIAL_HANDLERS['B'] + b';saveenv'):
            with self.assertRaises(RuntimeError):
                k.environment(record(166, {**self.values, b'boot_fastboot': handler}))
        self.link = None
        self.recovery.get.return_value['status']['configfile']['config']['mcu cartographer'] = {}
        with self.assertRaisesRegex(RuntimeError, 'native PR Touch'):
            k.run('trial', '1.1.8.0', 'stock')
        self.prompt.assert_not_called()
        self.writer.assert_not_called()
        self.rtc.write_text.assert_not_called()
        self.reboot.assert_not_called()

    def test_trial_hook_failure_restores_fastboot_and_bridge(self):
        self.trial_setup()
        self.recovery.arm.side_effect = FileExistsError
        with self.assertRaises(FileExistsError):
            k.run('trial', '1.1.8.0')
        self.assertTrue(k.prepared(k.inspect_pair(self.data, 'A')[1], 'A'))
        self.assertEqual(self.link, k.BRIDGE)
        self.recovery.disarm.assert_not_called()
        self.rtc.write_text.assert_not_called()
        self.reboot.assert_not_called()

    def test_trial_uncertain_rtc_or_failed_reboot_keeps_stock_and_cleanup(self):
        for flag in ('0x0', '0x5f'):
            self.trial_setup()
            self.link = k.BRIDGE
            self.rtc.read_text.return_value = flag
            self.reboot.side_effect = OSError('reboot failed')
            with self.assertRaises((RuntimeError, OSError)):
                k.run('trial', '1.1.8.0')
            self.assertEqual(self.reboot.call_count, int(flag == '0x5f'))
            self.rtc.write_text.assert_called_once_with('bootloader\n')
            self.recovery.disarm.assert_not_called()
            self.assertEqual(self.link, k.ROUTE)
            self.assertIn('RTC may still be armed', self.console.getvalue())
            self.assertTrue(all(k.saved(r[b'boot_partition'], r[b'root_partition']) == 'A'
                                for r in k.inspect_pair(self.data, 'A')[1]))

    def test_trial_cleanup_only_on_exact_subsequent_boot(self):
        self.trial_setup()
        k.run('trial', '1.1.8.0')
        fingerprint = k.trial_digest(self.data)
        for previous, digest in [('new', fingerprint), ('old', '0' * 64)]:
            with self.assertRaises(RuntimeError):
                k.finish_trial(previous, 'B', k.CUSTOM, digest)
        with patch.object(k.time, 'monotonic', return_value=181), self.assertRaises(RuntimeError):
            k.finish_trial('old', 'B', k.CUSTOM, fingerprint)
        self.info = 'B', 'A', k.CUSTOM
        with patch.object(Path, 'read_text', return_value='root=/dev/mmcblk0p7'), self.assertRaises(RuntimeError):
            k.finish_trial('old', 'B', k.CUSTOM, fingerprint)
        self.assertEqual(self.calls, [('A', True)])

    def test_incomplete_trial_cleanup_recoverable_on_stock(self):
        self.trial_setup()
        k.run('trial', '1.1.8.0')
        self.rtc.read_text.return_value = '0x0\n'
        self.link = k.BRIDGE
        k.run('summary', '1.1.8.0')
        self.assertIn('Trial cleanup pending', self.console.getvalue())
        for action in ('switch', 'install', 'trial', 'trial-available'):
            with self.assertRaises(RuntimeError):
                k.run(action, '1.1.8.0')
        self.assertEqual(self.calls, [('A', True)])
        self.prompt.return_value = 'PREPARE A'
        k.run('prepare', '1.1.8.0')
        self.assertTrue(k.prepared(k.inspect_pair(self.data, 'A')[1], 'A'))
        self.reboot.assert_called_once()

    def test_root_requires_all_three_sources(self):
        arg = 'root=/dev/mmcblk0p7'
        mount = '1 0 179:7 / /rom ro'
        self.assertEqual(k.running(arg, arg + '\0', mount), 'B')
        for cmd in ('', arg + '0', arg + ' ' + arg, arg.replace('7', '6')):
            with self.assertRaises(RuntimeError):
                k.running(cmd, arg, mount)
        with self.assertRaises(RuntimeError):
            k.running(arg, arg, mount.replace(':7', ':6'))
        with self.assertRaises(RuntimeError):
            k.saved(b'bootA', b'rootfsB')

    def test_ota_starts_verified_dual_launcher_on_opposite_stock_slot_only(self):
        for active, version, build in [('B', '1.1.8.0', k.STOCK), ('A', '1.1.8.2', k.STOCK_182),
                                       ('B', '1.1.9.9', k.STOCK_182)]:
            self.info = active, active, build
            previous = k.OTHER[active]
            route = k.DUAL_ROUTES[previous]
            with patch.object(k.launcher, 'exclusive'), patch.object(os.path, 'lexists', return_value=False), \
                    patch.object(Path, 'exists', side_effect=[False, True]), patch.object(k.time, 'sleep'), \
                    patch.object(os, 'readlink', side_effect=[str(route), str(k.BRIDGE), '/dev/pts/1']):
                k.run('ota-bridge', version)
            self.launcher.assert_called_with(previous, k.DUAL)
            self.reboot.assert_called_once_with(['/etc/init.d/cartographer', 'start'], check=True, timeout=15)
            self.reboot.reset_mock()
        self.writer.assert_not_called()

    def test_ota_bridge_rejects_conflicts_and_timeout(self):
        self.link = k.DUAL_ROUTES['B']
        for info, mode in [(('A', 'B', k.STOCK), 'cartographer'), (('A', 'A', k.DUAL), 'cartographer'),
                           (('A', 'A', 'unknown'), 'cartographer'),
                           (('A', 'A', k.STOCK), 'stock'), (('B', 'B', k.STOCK), 'cartographer')]:
            self.info = info
            with self.assertRaises(RuntimeError):
                k.run('ota-bridge', '1.1.8.0', mode)
        self.info = 'A', 'A', k.STOCK
        with patch.object(os.path, 'lexists', return_value=True), self.assertRaises(RuntimeError):
            k.run('ota-bridge', '1.1.8.0')
        self.reboot.assert_not_called()
        with patch.object(k.launcher, 'exclusive'), patch.object(os.path, 'lexists', return_value=False), \
                patch.object(Path, 'exists', return_value=False), patch.object(k.time, 'sleep'), \
                self.assertRaisesRegex(RuntimeError, 'did not return'):
            k.run('ota-bridge', '1.1.8.0')
        self.reboot.assert_called_once()
        self.writer.assert_not_called()

    def test_corrupt_queued_unknown_and_inconsistent_fail_closed(self):
        raw = self.data[0]
        for bad in [raw[:-1], bytes([raw[0] ^ 1]) + raw[1:],
                    record(165, {**self.b, b'swu_mode': b'now_B_next_A'}),
                    record(165, {**self.b, b'swu_next': b'reboot'}),
                    record(165, {**self.b, b'boot_fastboot': b'other'}),
                    record(165, {**self.b, b'unrelated': b'changed'}),
                    record(166, self.b)]:
            with self.assertRaises(RuntimeError):
                k.inspect_pair((bad, self.data[1]), 'A')
        with self.assertRaises(RuntimeError):
            k.inspect_pair(self.data, 'B')
        self.assertEqual(k.inspect_pair((record(255, self.a), record(0, self.b)), 'B')[0], 1)

    def test_read_only_cancel_and_incompatible(self):
        for action in ('verify', 'A', 'B', 'prepare-check', 'prepare'):
            k.run(action, '1.1.8.0')
        for version in ('', '1.1.7.0', '1.1.8.2'):
            with self.assertRaises(RuntimeError):
                k.run('B', version)
        self.prompt.return_value = 'SWITCH B'
        original = self.hashes.side_effect
        self.hashes.side_effect = lambda p: 'unknown' if p == k.part(4) else original(p)
        with self.assertRaisesRegex(RuntimeError, 'p4'):
            k.run('B', '1.1.8.0')
        self.writer.assert_not_called()
        self.assertEqual(self.link, k.BRIDGE)

    def test_two_stock_slots_without_custom_kernel_or_launcher(self):
        self.hashes.side_effect = lambda p: k.PARTITIONS[4] if p in (k.part(4), k.part(5)) else k.ROOT_HASH
        for mode, route in [('cartographer', k.BRIDGE), ('stock', None)]:
            self.link = route
            for active, target in [('A', 'B'), ('B', 'A')]:
                self.info = active, active, k.STOCK
                self.prompt.return_value = 'SWITCH ' + target
                k.run('verify', '1.1.8.0', mode)
                k.run(target, '1.1.8.0', mode)
                self.assertEqual(self.info, (active, target, k.STOCK))
                self.assertEqual(self.link, route)
        self.assertIn('p5 verified as stock', self.console.getvalue())
        self.launcher.assert_not_called()
        k.relink.assert_not_called()

    def test_release_metadata_matches_local_pins_and_check_identifies_boot_images(self):
        release = json.loads((ROOT / 'installer/kernel_release.json').read_text())
        self.assertEqual(release['boot_b_sha256'], k.PARTITIONS[5])
        self.assertEqual(release['dual']['boot_sha256'], writer.DUAL_PADDED)
        self.assertEqual(set(release['dual']['firmware']), set(k.STOCK_NOTES))
        self.assertIn(writer.PREVIOUS, release['replaces'])
        with patch.object(k, 'remote_release', return_value=release) as remote:
            for active, build in [('A', k.STOCK), ('B', k.CUSTOM)]:
                self.info = active, active, build
                k.run('check', '1.1.8.0')
                self.assertEqual(self.console.getvalue().splitlines()[-1], 'installed')
            self.assertEqual(remote.call_count, 2)
            remote.reset_mock()
            for image, expected in [(k.PARTITIONS[4], 'not_installed'), (writer.PREVIOUS, 'available'),
                                    ('unrecognized', 'unknown')]:
                self.hashes.side_effect = lambda p: image if p == k.part(5) else k.PARTITIONS[4]
                self.assertEqual(k.kernel_update_status('1.1.8.0', True), expected)
            self.assertEqual(k.kernel_update_status('1.1.9.0', True), 'unsupported')
            remote.assert_not_called()
        self.assertTrue(all(c.args[0] in (k.part(4), k.part(5)) for c in self.hashes.call_args_list))
        self.writer.assert_not_called()
        self.prompt.assert_not_called()
        k.guard.assert_not_called()
        k.relink.assert_not_called()

    def test_remote_check_is_metadata_only_and_requires_a_compatible_successor(self):
        new = dict(model='F008', firmware='1.1.8.0', boot_b_sha256='a' * 64, replaces=[k.PARTITIONS[5]])
        with patch.object(k, 'output', return_value=b'test/plus'), \
                patch.object(k, 'urlopen', return_value=io.BytesIO(json.dumps(new).encode())) as get:
            self.assertEqual(k.kernel_update_status('1.1.8.0', True), 'new_installer')
            get.assert_called_once_with('https://raw.githubusercontent.com/Rcpilot33/k2-improvements/'
                                        'refs/heads/test/plus/installer/kernel_release.json', timeout=5)
        for bad in [dict(new, model='F012'), dict(new, firmware='1.1.8.2'), dict(new, replaces=[]),
                    dict(new, boot_b_sha256=writer.PREVIOUS), dict(new, boot_b_sha256=k.PARTITIONS[4]),
                    dict(new, boot_b_sha256='invalid'), None, TimeoutError(), ValueError()]:
            with patch.object(k, 'remote_release', side_effect=[bad]) as remote:
                self.assertEqual(k.kernel_update_status('1.1.8.0', False), 'installed')
                remote.assert_not_called()
                self.assertEqual(k.kernel_update_status('1.1.8.0', True), 'installed_offline')
        self.writer.assert_not_called()

    def test_incompatible_or_unknown_b_never_offered(self):
        original = self.hashes.side_effect
        self.link = None
        with self.assertRaisesRegex(RuntimeError, 'Cartographer'):
            k.run('B', '1.1.8.0', 'stock')
        self.link = k.BRIDGE
        for img in ('unknown', writer.PREVIOUS):
            self.hashes.side_effect = lambda p: img if p == k.part(5) else original(p)
            with self.assertRaisesRegex(RuntimeError, 'p5'):
                k.run('B', '1.1.8.0')
        self.hashes.side_effect = original
        self.launcher.side_effect = RuntimeError('missing launcher')
        with self.assertRaisesRegex(RuntimeError, 'missing launcher'):
            k.run('B', '1.1.8.0')
        self.prompt.assert_not_called()
        self.writer.assert_not_called()

    def test_root_changed_during_confirmation_blocks_switch(self):
        original = self.hashes.side_effect

        def confirm(prompt):
            self.hashes.side_effect = lambda p: 'updated' if p == k.part(7) else original(p)
            return 'SWITCH B'

        self.prompt.side_effect = confirm
        with self.assertRaisesRegex(RuntimeError, 'p7'):
            k.run('B', '1.1.8.0')
        self.writer.assert_not_called()
        k.relink.assert_not_called()

    def test_install_while_on_b_or_pending_never_writes(self):
        with patch.object(writer, 'flash') as flash:
            self.data = self.data[0], record(166, self.b)
            self.link = k.ROUTE
            self.info = 'B', 'B', k.CUSTOM
            k.run('install', '1.1.8.0')
            for info in [('A', 'B', k.STOCK), ('B', 'A', k.CUSTOM), ('B', 'B', k.STOCK)]:
                self.info = info
                self.link = k.BRIDGE if info[2] == k.STOCK else k.ROUTE
                with self.assertRaises(RuntimeError):
                    k.run('install', '1.1.8.0')
            flash.assert_not_called()
        self.writer.assert_not_called()
        self.prompt.assert_not_called()

    def test_opt_in_install_fresh_upgrade_and_repeat_without_selection(self):
        for initial in (k.PARTITIONS[4], writer.PREVIOUS, k.PARTITIONS[5], writer.DUAL_PADDED):
            with tempfile.TemporaryDirectory() as d, patch.object(writer, 'check_storage'), \
                    patch.object(k, 'ROUTE', Path(d) / 'launcher'), \
                    patch.object(checks, 'ROUTE', k.ROUTE), \
                    patch.dict(k.DUAL_ROUTES, {'B': Path(d) / 'dual-p7'}), \
                    patch.object(k, 'launcher_image', return_value=b'launcher'), \
                    patch.object(writer, 'load_image', return_value=b'image') as load:
                legacy = initial == k.PARTITIONS[5]
                route = k.ROUTE if legacy else k.DUAL_ROUTES['B']
                expected = initial if legacy else writer.DUAL_PADDED
                images = dict(k.PARTITIONS)
                images[5] = initial
                self.hashes.side_effect = lambda p: next(v for n, v in images.items() if k.part(n) == p)

                def write_b(prior, data, recheck, target):
                    self.assertEqual(target, 'B')
                    self.assertEqual(prior, initial)
                    self.assertEqual(data, b'image')
                    recheck()
                    images[5] = writer.DUAL_PADDED

                with patch.object(writer, 'flash', side_effect=write_b) as flash:
                    self.prompt.return_value = 'SWITCH B'
                    k.run('install', '1.1.8.0')
                    if initial == expected:
                        load.assert_not_called()
                    else:
                        load.assert_called_once_with(writer.DUAL_PADDED)
                    flash.assert_not_called()
                    self.assertFalse(route.exists())
                    self.prompt.return_value = 'INSTALL B'
                    k.run('install', '1.1.8.0')
                    self.assertEqual(route.read_bytes(), b'launcher')
                    self.assertTrue(os.access(route, os.X_OK))
                    load.reset_mock()
                    k.run('install', '1.1.8.0')
                    load.assert_not_called()
                    self.assertEqual(flash.call_count, int(initial != expected))
                    self.assertEqual(images[5], expected)
        self.writer.assert_not_called()
        k.relink.assert_not_called()

    def test_install_rejects_wrong_root_unknown_image_and_probe(self):
        original = self.hashes.side_effect
        with patch.object(writer, 'flash') as flash:
            for n in (4, 5, 6, 7):
                self.hashes.side_effect = lambda p: 'unknown' if p == k.part(n) else original(p)
                with self.assertRaisesRegex(RuntimeError, 'p%d' % n):
                    k.run('install', '1.1.8.0')
            for version, mode in [('1.1.8.2', 'cartographer'), ('1.1.8.0', 'stock')]:
                with self.assertRaises(RuntimeError):
                    k.run('install', version, mode)
            flash.assert_not_called()
        self.prompt.assert_not_called()

    def setup_182(self, active):
        values = k.select({b'version': b'1.1.8.2'}, active, True)
        canonical = k.select(values, 'A', True)
        self.mock('BASELINE_182', hashlib.sha256(b'\0'.join(
            sorted(a + b'=' + b for a, b in canonical.items()))).hexdigest())
        self.data = record(179, {**values, b'swu_next': b'reboot'}), record(180, values)
        self.info = active, active, k.STOCK_182
        self.link = k.BRIDGE
        images = dict(zip(writer.SLOTS[active], k.STOCK_PAIRS['1.1.8.2']))
        images.update(zip(writer.SLOTS[k.OTHER[active]], k.STOCK_PAIRS['1.1.8.0']))
        self.hashes.side_effect = lambda p: next(
            (v for n, v in images.items() if k.part(n) == p), k.LOCAL_OTA)
        return images

    def test_only_identical_previous_completed_update_record_is_allowed(self):
        self.setup_182('B')
        i, records = k.inspect_pair(self.data, 'B')
        self.assertEqual(i, 1)
        self.assertFalse(k.prepared(records, 'B'))
        for bad in (k.select(records[0], 'A', True), {**records[0], b'swu_mode': b'now_B_next_A'}):
            with self.assertRaises(RuntimeError):
                k.inspect_pair((record(179, bad), self.data[1]), 'B')
        with self.assertRaises(RuntimeError):
            k.inspect_pair((record(181, records[0]), self.data[1]), 'B')

    def setup_downgrade(self, active='B'):
        current = k.select({b'version': b'1.1.8.0', b'old_version': b'1.1.8.2',
                            b'unrelated': b'preserve=this'}, active, True)
        canonical = k.select(current, 'A', True)
        self.mock('BASELINE_180_FROM_182', hashlib.sha256(b'\0'.join(
            sorted(a + b'=' + b for a, b in canonical.items()))).hexdigest())
        previous = {**current, b'swu_next': b'reboot'}
        self.data = record(195, current), record(194, previous)
        self.info = active, active, k.STOCK
        return current, previous

    def test_stock_a_downgrade_uses_local_dual_for_b_without_download(self):
        self.setup_downgrade('A')
        images = dict(zip((4, 6), k.STOCK_PAIRS['1.1.8.0']))
        images.update(zip((5, 7), k.STOCK_PAIRS['1.1.8.2']))
        self.hashes.side_effect = lambda p: next(v for n, v in images.items() if p == k.part(n))
        payload = b'dual'
        padded = payload.ljust(512, b'\0')
        pin = writer.sha(padded)

        def copy(source, hashes, data, expected, recheck):
            self.assertEqual((source, hashes, data, expected), ('A', images, padded, pin))
            self.assertTrue(k.prepared(k.inspect_pair(self.data, 'A')[1], 'A'))
            recheck()
            images[5], images[7] = pin, images[6]

        with tempfile.TemporaryDirectory() as d, patch.multiple(
                writer, UDISK=Path(d), SIZE=512, DUAL_SIZE=len(payload),
                DUAL_HASH=writer.sha(payload), DUAL_PADDED=pin), \
                patch.dict(k.BUILDS, {pin: (None, k.DUAL)}), \
                patch.dict(k.DUAL_ROUTES, {'B': Path(d) / 'dual-p7'}), \
                patch.object(writer, 'check_storage'), patch.object(writer, 'download_image') as download, \
                patch.object(k, 'launcher_image', return_value=b'launcher') as launcher, \
                patch.object(k.kernel_sync, 'install_pair', side_effect=copy) as sync:
            (Path(d) / 'k2-plus-dual-8ms.img').write_bytes(payload)
            k.run('install', '1.1.8.0')
            self.writer.assert_not_called()
            sync.assert_not_called()
            self.prompt.return_value = 'INSTALL B'
            k.run('install', '1.1.8.0')
            k.run('install', '1.1.8.0')
            k.run('verify', '1.1.8.0')
            sync.assert_called_once()
            launcher.assert_called_with('B', k.DUAL)
            download.assert_not_called()
            self.assertEqual(self.info, ('A', 'A', k.STOCK))
            self.assertEqual(k.kernel_update_status('1.1.8.0', False), 'installed')
        self.reboot.assert_not_called()
        k.relink.assert_not_called()

    def test_downgrade_requires_matching_history_and_completed_update(self):
        current, previous = self.setup_downgrade()
        for pair in (self.data, self.data[::-1]):
            index, records = k.inspect_pair(pair, 'B')
            self.assertEqual(records[index], current)
            self.assertFalse(k.prepared(records, 'B'))
        for bad in (k.select(previous, 'A', True), {**previous, b'swu_next': b'other'},
                    {**previous, b'swu_mode': b'now_B_next_A'}, {**previous, b'unrelated': b'changed'}):
            with self.assertRaises(RuntimeError):
                k.inspect_pair((self.data[0], record(194, bad)), 'B')
        with self.assertRaisesRegex(RuntimeError, 'pending'):
            k.inspect_pair((self.data[0], record(196, previous)), 'B')
        for change in ({b'old_version': b'1.1.9.9'}, {b'unrelated': b'changed'}):
            with self.assertRaisesRegex(RuntimeError, 'Unqualified'):
                k.inspect_pair((record(195, {**current, **change}), self.data[1]), 'B')
        original = {**current, b'old_version': b'1.1.6.4'}
        self.mock('BASELINE', hashlib.sha256(b'\0'.join(
            sorted(a + b'=' + b for a, b in k.select(original, 'A', True).items()))).hexdigest())
        with self.assertRaisesRegex(RuntimeError, 'Different settings versions'):
            k.inspect_pair((self.data[0], record(194, original)), 'B')
        self.writer.assert_not_called()

    def test_downgrade_sync_keeps_custom_kernel_and_stock_boot(self):
        current, _ = self.setup_downgrade()
        images = {4: writer.DUAL_PADDED, 6: k.STOCK_PAIRS['1.1.8.2'][1]}
        images[5], images[7] = k.STOCK_PAIRS['1.1.8.0']
        self.hashes.side_effect = lambda p: next(v for n, v in images.items() if p == k.part(n))

        def sync(source, hashes, data, expected, recheck):
            self.assertEqual((source, hashes, data, expected), ('B', images, None, writer.DUAL_PADDED))
            self.assertEqual(k.inspect_pair(self.data, 'B')[1], [current, current])
            recheck()
            images[6] = images[7]

        with patch.dict(k.DUAL_ROUTES, {'A': Path(__file__)}), patch.object(writer, 'check_storage'), \
                patch.object(k, 'launcher_image'), patch.object(writer, 'load_image') as load, \
                patch.object(writer, 'flash') as flash, patch.object(k.kernel_sync, 'install_pair', side_effect=sync) as copy:
            k.run('install', '1.1.8.0')
            self.writer.assert_not_called()
            copy.assert_not_called()
            self.prompt.return_value = 'INSTALL A'
            k.run('install', '1.1.8.0')
            k.run('install', '1.1.8.0')
            copy.assert_called_once()
            load.assert_not_called()
            flash.assert_not_called()
        self.assertEqual(self.calls, [('B', True)])
        self.assertEqual(self.info, ('B', 'B', k.STOCK))
        self.reboot.assert_not_called()
        k.relink.assert_not_called()

    def test_advanced_overview_previews_both_slots_without_full_root_reads(self):
        images = self.setup_182('B')
        previews = {writer.sha(b'a' * 65536): '1.1.8.0', writer.sha(b'b' * 65536): '1.1.8.2'}
        self.assertEqual(set(k.ROOT_PREVIEWS.values()), set(k.STOCK_PAIRS))
        with patch.object(k, 'ROOT_PREVIEWS', previews), patch.object(
                Path, 'open', side_effect=[io.BytesIO(b'a' * 65537), io.BytesIO(b'b' * 65537)]):
            k.run('status', '1.1.8.2')
        text = self.console.getvalue()
        self.assertTrue(text.startswith('  Slot    Kernel'))
        for label in ('Installed firmware', 'Running root', 'Running kernel', 'Saved boot and root'):
            self.assertNotIn(label, text)
        self.assertRegex(text, r'A +Stock 1\.1\.8\.0 +1\.1\.8\.0 +-')
        self.assertRegex(text, r'B +Stock 1\.1\.8\.2 +1\.1\.8\.2 +Running, Next boot')
        self.assertIn('Switching is blocked', text)
        self.assertEqual([c.args[0] for c in self.hashes.call_args_list], [k.part(4), k.part(5)])
        self.console.truncate(0)
        self.console.seek(0)
        images[4], images[5] = writer.DUAL_PADDED, 'unknown'
        self.info = 'B', 'A', k.STOCK_182
        with patch.object(Path, 'open', side_effect=[io.BytesIO(b'unknown'), OSError('busy')]):
            k.run('status', '1.1.8.2')
        text = self.console.getvalue()
        self.assertRegex(text, r'A +Custom 8 ms \(dual\) +Unknown +Next boot')
        self.assertRegex(text, r'B +Unknown +Unreadable +Running')
        self.assertIn('Running and saved slots differ. Do not update firmware.', text)
        k.guard.assert_not_called()
        self.writer.assert_not_called()
        self.reboot.assert_not_called()

    def test_homed_verify_checks_mixed_pair_and_preserves_write_guards(self):
        images = self.setup_182('B')
        status = self.ready_status()
        status['toolhead']['homed_axes'] = 'xyz'

        def response(url, timeout):
            result = {'objects': list(status)} if url.endswith('/list') else {'status': status}
            return io.BytesIO(json.dumps({'result': result}).encode())

        k.guard.side_effect = REAL_GUARD
        with patch.object(checks, 'urlopen', side_effect=response), patch.object(checks, 'probe') as probe:
            k.run('verify', '1.1.8.2')
            self.assertEqual(probe.call_count, 2)
            self.assertIn('Running root          B (p7)', self.console.getvalue())
            self.assertIn('Switching is blocked', self.console.getvalue())
            self.assertIn('Keep slot B selected', self.console.getvalue())
            images[4], images[6] = images[5], images[7]
            k.run('verify', '1.1.8.2')
            self.assertIn('Both slots and the active setup verified', self.console.getvalue())
            for action in ('install', 'switch', 'A', 'B', 'prepare-check', 'prepare'):
                with self.assertRaisesRegex(RuntimeError, 'unhomed'):
                    k.run(action, '1.1.8.2')
            images[6] = 'invalid'
            with self.assertRaisesRegex(RuntimeError, 'p6'):
                k.run('verify', '1.1.8.2')
        self.prompt.assert_not_called()
        self.writer.assert_not_called()
        self.reboot.assert_not_called()
        k.relink.assert_not_called()

    def test_post_ota_mixed_pair_never_switches_or_copies_during_prepare(self):
        self.setup_182('B')
        self.prompt.return_value = 'y'
        with patch.object(k.kernel_sync, 'install_pair') as copy:
            with self.assertRaises(RuntimeError):
                k.run('switch', '1.1.8.2')
            self.prompt.return_value = ''
            k.run('prepare-check', '1.1.8.2')
            k.run('prepare', '1.1.8.2')
            with self.assertRaises(RuntimeError):
                k.run('install', '1.1.8.2', 'stock')
            copy.assert_not_called()
        self.writer.assert_not_called()
        self.reboot.assert_not_called()

    def test_opt_in_firmware_sync_after_ota_in_both_directions(self):
        for active, target in [('A', 'B'), ('B', 'A')]:
            for matching in (True, False):
                images = self.setup_182(active)
                boot, root = writer.SLOTS[target]
                if matching:
                    images[boot] = writer.DUAL_PADDED
                    self.assertEqual(k.kernel_update_status('1.1.8.2', False), 'sync_required')
                original = images.copy()
                with tempfile.TemporaryDirectory() as d, patch.object(writer, 'check_storage'), \
                        patch.dict(k.DUAL_ROUTES, {target: Path(d) / 'probe'}), \
                        patch.object(k, 'launcher_image', return_value=b'launcher'), \
                        patch.object(writer, 'load_image', return_value=b'image') as load, \
                        patch.object(writer, 'flash') as flash:
                    def copy(source, hashes, data, expected, recheck):
                        self.assertTrue(k.prepared(k.inspect_pair(self.data, source)[1], source))
                        self.assertEqual((source, hashes), (active, original))
                        self.assertEqual(data, None if matching else b'image')
                        self.assertEqual(expected, writer.DUAL_PADDED)
                        recheck()
                        images[root] = images[writer.SLOTS[source][1]]
                        if data:
                            images[boot] = expected

                    with patch.object(k.kernel_sync, 'install_pair', side_effect=copy) as install:
                        self.prompt.return_value = ''
                        k.run('install', '1.1.8.2')
                        self.assertEqual(images, original)
                        install.assert_not_called()
                        self.prompt.return_value = 'INSTALL ' + target
                        k.run('install', '1.1.8.2')
                        k.run('install', '1.1.8.2')
                        install.assert_called_once()
                        flash.assert_not_called()
                        if matching:
                            load.assert_not_called()
                        else:
                            self.assertTrue(load.called)
                            self.assertTrue(all(call.args == (writer.DUAL_PADDED,)
                                                for call in load.call_args_list))
                        self.assertEqual(k.kernel_update_status('1.1.8.2', False), 'installed')
                        release = json.loads((ROOT / 'installer/kernel_release.json').read_text())
                        with patch.object(k, 'remote_release', return_value=release):
                            self.assertEqual(k.kernel_update_status('1.1.8.2', True), 'installed')
                        k.run('verify', '1.1.8.2')
                        self.assertEqual(self.info, (active, active, k.STOCK_182))
        self.reboot.assert_not_called()
        k.relink.assert_not_called()

    def test_original_b_build_rejected_on_a_and_before_failed_preflight(self):
        images = self.setup_182('B')
        images[4] = k.PARTITIONS[5]
        with self.assertRaisesRegex(RuntimeError, 'B-only'):
            k.run('install', '1.1.8.2')
        images[4] = k.PARTITIONS[4]
        with patch.object(writer, 'check_storage'), patch.object(k, 'launcher_image'), \
                patch.object(writer, 'load_image', side_effect=RuntimeError('missing image')), \
                patch.object(k.kernel_sync, 'install_pair') as copy:
            with self.assertRaisesRegex(RuntimeError, 'missing image'):
                k.run('install', '1.1.8.2')
            copy.assert_not_called()
        self.writer.assert_not_called()
        self.prompt.assert_not_called()

    def test_download_failure_leaves_post_ota_stock_and_settings_untouched(self):
        images = self.setup_182('B')
        original = images.copy()
        with tempfile.TemporaryDirectory() as d, patch.object(writer, 'UDISK', Path(d)), \
                patch.object(writer, 'check_storage'), patch.object(k, 'launcher_image'), \
                patch.object(writer, 'build_opener') as opener, patch.object(writer, 'flash') as flash, \
                patch.object(k.kernel_sync, 'install_pair') as copy, patch.object(writer, 'store_once') as store:
            opener.return_value.open.side_effect = TimeoutError()
            for action in ('summary', 'check-local', 'verify'):
                k.run(action, '1.1.8.2')
            with self.assertRaisesRegex(RuntimeError, 'Cartographer'):
                k.run('install', '1.1.8.2', 'stock')
            opener.assert_not_called()
            with self.assertRaisesRegex(RuntimeError, 'interrupted'):
                k.run('install', '1.1.8.2')
            opener.return_value.open.assert_called_once_with(
                writer.RELEASE + 'k2-plus-dual-8ms.img', timeout=30)
            self.assertEqual(list(Path(d).iterdir()), [])
            self.assertEqual(images, original)
            for action in (copy, flash, store, self.writer, self.prompt, self.reboot, k.relink):
                action.assert_not_called()

    def test_custom_a_switch_and_return(self):
        images = self.setup_182('B')
        images[4], images[6] = writer.DUAL_PADDED, images[7]
        self.prompt.return_value = 'y'
        k.run('switch', '1.1.8.2')
        self.assertEqual(self.link, k.DUAL_ROUTES['A'])
        self.info = 'A', 'A', k.DUAL
        k.run('switch', '1.1.8.2')
        self.assertEqual(self.calls, [('A', False), ('B', False)])
        self.assertEqual(self.reboot.call_count, 2)
        self.assertEqual([c.args for c in self.recovery.arm.call_args_list],
                         [('A', k.DUAL, [1, 2]), ('B', k.STOCK_182, [1, 2])])

    def test_failed_linux_reboot_disarms_one_shot(self):
        self.prompt.return_value = 'y'
        self.reboot.side_effect = OSError('reboot failed')
        with self.assertRaisesRegex(OSError, 'reboot failed'):
            k.run('switch', '1.1.8.0')
        self.recovery.arm.assert_called_once_with('B', k.CUSTOM, [1, 2])
        self.recovery.disarm.assert_called_once_with()

    def test_switch_round_trip_and_pending_reboot(self):
        self.prompt.return_value = 'SWITCH B'
        k.run('B', '1.1.8.0')
        self.assertEqual(self.link, k.ROUTE)
        self.assertEqual(self.info, ('A', 'B', k.STOCK))
        for action in ('ota', 'A', 'B', 'prepare'):
            with self.assertRaises(RuntimeError):
                k.run(action, '1.1.8.0')
        self.info = 'B', 'B', k.CUSTOM
        k.run('ota', '1.1.8.0')
        self.assertIn('A (p4/p6)', self.console.getvalue())
        self.assertIn('HOLD', self.console.getvalue())
        k.run('prepare', '1.1.8.0')
        self.assertEqual(self.info, ('B', 'B', k.CUSTOM))
        self.prompt.return_value = 'SWITCH A'
        k.run('A', '1.1.8.0')
        self.assertEqual(self.calls, [('B', False), ('A', False)])
        self.assertEqual(self.link, k.ROUTE)  # Restored by the launcher on A startup.
        self.reboot.assert_not_called()

    def test_warm_round_trip_checks_saved_pair_and_probes_before_reboot(self):
        self.prompt.side_effect = ['SWITCH B', 'REBOOT B', 'SWITCH A', 'REBOOT A']
        for source, target in [('A', 'B'), ('B', 'A')]:
            self.hashes.reset_mock()
            self.reboot.reset_mock()
            k.run(target, '1.1.8.0')
            self.reboot.assert_called_once_with(['/sbin/reboot'], check=True, timeout=10)
            self.assertEqual(self.info[:2], (source, target))
            self.assertEqual(k.guard.call_args.args, (self.info, k.ROUTE))
            for n in (6, 7):
                self.assertEqual(sum(c.args == (k.part(n),) for c in self.hashes.call_args_list), 1)
            self.info = target, target, k.CUSTOM if target == 'B' else k.STOCK

    def test_summary_shows_current_and_pending_boot_without_guessing_by_letter(self):
        k.run('summary', '1.1.8.0')
        self.hashes.assert_not_called()
        self.assertIn('Current kernel        Stock (A)', self.console.getvalue())
        self.assertIn('Next boot             Stock (A)', self.console.getvalue())
        self.info = 'A', 'B', k.STOCK
        for image, label in [(k.PARTITIONS[4], 'Stock'), (k.PARTITIONS[5], 'Custom'), ('other', 'Unknown')]:
            self.console.truncate(0)
            self.console.seek(0)
            self.hashes.side_effect = lambda p: image
            k.run('summary', '1.1.8.0')
            self.assertIn('Next boot             %s (B)' % label, self.console.getvalue())
            self.assertIn('Restart pending', self.console.getvalue())
        self.writer.assert_not_called()
        self.reboot.assert_not_called()

    def test_switch_kernels_one_confirmation_each_way(self):
        for source, target, name in [('A', 'B', 'Custom (B)'), ('B', 'A', 'Stock (A)')]:
            self.prompt.reset_mock()
            self.prompt.return_value = 'Y'
            self.reboot.reset_mock()
            k.run('switch', '1.1.8.0')
            self.assertEqual(self.info[:2], (source, target))
            self.assertIn('Switch to             ' + name, self.console.getvalue())
            self.prompt.assert_called_once_with('  Switch kernels and reboot? [y/N] ')
            self.reboot.assert_called_once_with(['/sbin/reboot'], check=True, timeout=10)
            self.assertEqual(k.guard.call_args.args, (self.info, k.ROUTE))
            self.info = target, target, k.CUSTOM if target == 'B' else k.STOCK
        self.assertEqual(self.calls, [('B', False), ('A', False)])

    def test_custom_b_preparation_protects_running_slot_without_switching(self):
        self.data = record(165, self.a), record(166, self.b)
        self.info = 'B', 'B', k.CUSTOM
        self.link = k.ROUTE
        k.run('summary', '1.1.8.0')
        self.assertIn('overwrite stock A', self.console.getvalue())
        self.prompt.return_value = 'PREPARE A'
        k.run('prepare', '1.1.8.0')
        self.writer.assert_not_called()
        self.prompt.return_value = 'PREPARE B'
        k.run('prepare', '1.1.8.0')
        k.run('prepare', '1.1.8.0')
        self.assertEqual(self.calls, [('B', True), ('B', True)])
        self.assertEqual(self.link, k.ROUTE)
        self.reboot.assert_not_called()

    def test_pr_touch_permanent_switch_and_return_on_both_slot_layouts(self):
        self.factory_setup()
        for version, stock, custom in [('1.1.8.0', 'A', 'B'), ('1.1.8.2', 'B', 'A')]:
            with self.subTest(version=version):
                if version == '1.1.8.2':
                    images = self.setup_182(stock)
                    images[4], images[6] = writer.DUAL_PADDED, images[7]
                else:
                    self.stack.enter_context(patch.dict(k.PARTITIONS, {5: writer.DUAL_PADDED}))
                self.link = None
                self.calls.clear()
                self.reboot.reset_mock()
                self.prompt.return_value = 'yes'
                k.run('switch', version, 'stock')
                self.assertEqual(self.info, (stock, custom, k.STOCK_NOTES[version]))
                with self.assertRaisesRegex(RuntimeError, 'pending boot'):
                    k.run('switch', version, 'stock')
                self.info = custom, custom, k.DUAL
                k.run('summary', version, 'stock')
                self.assertIn('Switch to stock ' + stock, self.console.getvalue())
                k.run('verify', version, 'stock')
                for action in ('install', 'prepare-check', 'prepare', 'trial', 'trial-available'):
                    with self.assertRaises(RuntimeError):
                        k.run(action, version, 'stock')
                k.run('switch', version, 'stock')
                self.assertEqual(self.info, (custom, stock, k.DUAL))
                self.assertEqual(self.calls, [(custom, False), (stock, False)])
                self.assertEqual(self.reboot.call_count, 2)
                for call in self.reboot.call_args_list:
                    self.assertEqual(call.args, (['/sbin/reboot'],))
                _, records = k.inspect_pair(self.data, stock)
                self.assertTrue(all(r[b'boot_fastboot'] == b'fastboot' for r in records))
        self.launcher.assert_not_called()
        k.relink.assert_not_called()
        self.recovery.before_switch.assert_not_called()
        self.recovery.arm.assert_not_called()
        self.rtc.write_text.assert_not_called()

    def test_pr_touch_manual_switch_rechecks_probe_before_reboot(self):
        self.factory_setup()
        self.link = None

        def answer(prompt):
            if 'REBOOT' in prompt:
                self.recovery.get.return_value['status'].pop('probe')
                return 'REBOOT B'
            return 'SWITCH B'

        self.prompt.side_effect = answer
        with patch.dict(k.PARTITIONS, {5: writer.DUAL_PADDED}), self.assertRaisesRegex(RuntimeError, 'native PR Touch'):
            k.run('B', '1.1.8.0', 'stock')
        self.assertEqual(self.calls, [('B', False)])
        self.reboot.assert_not_called()
        k.relink.assert_not_called()

    def test_pr_touch_switch_blocks_pending_conversion_invalid_probe_and_mixed_roots(self):
        self.factory_setup()
        self.link = None
        self.prompt.return_value = 'y'
        with patch.dict(k.PARTITIONS, {5: writer.DUAL_PADDED}):
            with patch.object(os.path, 'lexists', return_value=True), self.assertRaisesRegex(RuntimeError, 'pending probe'):
                k.run('switch', '1.1.8.0', 'stock')
            config = self.recovery.get.return_value['status']['configfile']['config']
            for invalid in ({}, {'prtouch_v3': {}, 'k2_cartographer_scan_guard': {}}):
                with patch.dict(config, invalid, clear=True), self.assertRaisesRegex(RuntimeError, 'native PR Touch'):
                    k.run('switch', '1.1.8.0', 'stock')
            self.prompt.assert_not_called()
            with patch.dict(k.PARTITIONS, {7: k.STOCK_PAIRS['1.1.8.2'][1]}), self.assertRaisesRegex(RuntimeError, 'Different firmware'):
                k.run('switch', '1.1.8.0', 'stock')
            self.prompt.return_value = ''
            k.run('switch', '1.1.8.0', 'stock')
        self.writer.assert_not_called()
        self.reboot.assert_not_called()
        k.relink.assert_not_called()

    def test_simple_stock_switch_and_preparation_on_b(self):
        self.link = None
        self.hashes.side_effect = lambda p: k.PARTITIONS[4] if p in (k.part(4), k.part(5)) else (
            k.ROOT_HASH if p in (k.part(6), k.part(7)) else k.LOCAL_OTA)
        self.prompt.return_value = 'yes'
        k.run('switch', '1.1.8.0', 'stock')
        self.assertIn('Switch to             Stock (B)', self.console.getvalue())
        self.info = 'B', 'B', k.STOCK
        self.prompt.return_value = 'PREPARE B'
        k.run('prepare', '1.1.8.0', 'stock')
        self.assertEqual(self.calls, [('B', False), ('B', True), ('B', True)])
        self.assertEqual(self.reboot.call_count, 1)
        self.recovery.arm.assert_not_called()
        self.launcher.assert_not_called()
        k.relink.assert_not_called()

    def test_simple_switch_cancellation_pending_and_verification_failure(self):
        for answer in ('', 'n', 'SWITCH B', 'no'):
            self.prompt.return_value = answer
            k.run('switch', '1.1.8.0')
        self.info = 'A', 'B', k.STOCK
        for action in ('switch', 'prepare-check', 'prepare'):
            with self.assertRaises(RuntimeError):
                k.run(action, '1.1.8.0')
        self.info = 'A', 'A', k.STOCK
        self.prompt.return_value = 'y'
        original = self.hashes.side_effect
        self.hashes.side_effect = lambda p: 'unknown' if p == k.part(7) else original(p)
        with self.assertRaisesRegex(RuntimeError, 'p7'):
            k.run('switch', '1.1.8.0')
        self.writer.assert_not_called()
        self.reboot.assert_not_called()
        k.relink.assert_not_called()

    def test_simple_switch_never_reboots_after_failed_save(self):
        self.prompt.return_value = 'y'
        self.writer.side_effect = OSError('readback failed')
        with self.assertRaisesRegex(OSError, 'readback failed'):
            k.run('switch', '1.1.8.0')
        self.reboot.assert_not_called()
        self.recovery.arm.assert_not_called()
        self.assertEqual(self.link, k.BRIDGE)

    def test_reboot_defaults_to_manual_including_eof_and_wrong_slot(self):
        for answer in ('', EOFError(), 'REBOOT A', 'yes'):
            self.prompt.side_effect = [answer]
            k.offer_reboot(self.info, 'B', self.data, k.ROUTE, k.CUSTOM)
        self.reboot.assert_not_called()
        self.recovery.arm.assert_not_called()

    def test_unsafe_or_changed_after_readback_blocks_reboot(self):
        for result in (RuntimeError('printing'), (b'changed', b'settings')):
            with patch.object(k, 'guard', side_effect=[result]):
                self.prompt.return_value = 'REBOOT B'
                with self.assertRaises(RuntimeError):
                    k.offer_reboot(self.info, 'B', self.data, k.ROUTE, k.CUSTOM)
        self.reboot.assert_not_called()
        self.recovery.arm.assert_not_called()

    def test_partial_preparation_retry_and_repeat(self):
        self.prompt.return_value = 'PREPARE A'
        self.writer.side_effect = lambda *a: self.write(*a) if not self.calls else self.fail_save()
        with self.assertRaises(OSError):
            k.run('prepare', '1.1.8.0')
        self.assertFalse(k.prepared(k.inspect_pair(self.data, 'A')[1]))
        self.writer.side_effect = self.write
        k.run('prepare', '1.1.8.0')
        k.run('prepare', '1.1.8.0')
        self.assertTrue(k.prepared(k.inspect_pair(self.data, 'A')[1]))
        self.assertEqual(self.calls, [('A', True), ('A', True)])
        k.run('ota', '1.1.8.0')
        self.assertIn('B (p5/p7)', self.console.getvalue())

    def fail_save(self):
        raise OSError('interrupted')

    def test_failed_save_restores_link_only_when_unchanged(self):
        self.prompt.return_value = 'SWITCH B'
        self.writer.side_effect = OSError('writer failed')
        with self.assertRaises(OSError):
            k.run('B', '1.1.8.0')
        self.assertEqual(self.link, k.BRIDGE)

        def lost_reply(*args):
            self.write(*args)
            self.fail_save()

        self.writer.side_effect = lost_reply
        with self.assertRaises(OSError):
            k.run('B', '1.1.8.0')
        self.assertEqual(self.link, k.ROUTE)
        self.assertEqual(self.info[1], 'B')

    def test_unexpected_readback(self):
        after = record(167, self.b), self.data[1]
        k.check_change(self.data, after, 1, self.b)
        for bad in [self.data, (after[0], after[0]), (after[0][:-1] + b'!', after[1])]:
            with self.assertRaises(RuntimeError):
                k.check_change(self.data, bad, 1, self.b)

    def test_rehearsal_precedes_write_and_readback_is_required(self):
        before = self.data
        expected = record(167, self.b), before[1]
        calls = []

        def vendor(args, **kwargs):
            self.assertEqual(args[0], k.SET)
            self.assertEqual(Path(args[-1]).read_bytes(), b'boot_partition bootB\nroot_partition rootfsB\n')
            calls.append(args[1])
            if args[1] == '-c':
                paths = [Path(row.split()[0]) for row in Path(args[2]).read_text().splitlines()]
                self.assertEqual(tuple(p.read_bytes() for p in paths), before)
                paths[0].write_bytes(expected[0])

        read = Path.read_text

        def fake_mounts(path):
            return 'none /tmp tmpfs rw\n' if str(path) == '/proc/mounts' else read(path)

        with patch.object(k.subprocess, 'run', side_effect=vendor), patch.object(os, 'sync'), \
                patch.object(Path, 'read_text', fake_mounts):
            with self.assertRaisesRegex(RuntimeError, 'changed before save'):
                VENDOR_SAVE(before, 1, self.b, False, lambda: expected)
            self.assertEqual(calls, ['-c'])
            with self.assertRaisesRegex(RuntimeError, 'readback'):
                VENDOR_SAVE(before, 1, self.b, False, lambda: before)
            self.assertEqual(calls, ['-c', '-c', '-s'])

    def ready_status(self):
        s = dict(webhooks=dict(state='ready'), motor_control=dict(motor_ready=True),
                 print_stats=dict(state='standby'), pause_resume=dict(is_paused=False),
                 virtual_sdcard=dict(is_active=False), idle_timeout=dict(state='Ready'),
                 toolhead=dict(homed_axes=''), k2_nozzle_video=dict(running=False))
        s['mcu cartographer'] = dict(mcu_version='CARTOGRAPHER v4 6.2.0')
        for heater in ('extruder', 'heater_bed', 'heater_generic chamber_heater'):
            s[heater] = dict(power=0, target=0, temperature=30)
        return s

    def test_only_probe_preparation_allows_residual_bed_and_chamber_heat(self):
        s = self.ready_status()
        s['extruder']['temperature'] = 49.99
        for heater in ('heater_bed', 'heater_generic chamber_heater'):
            with self.subTest(heater=heater), patch.dict(s[heater], temperature=50):
                k.idle(s, allow_homed=True, allow_warm_bed_chamber=True)
                for homed_allowed in (False, True):
                    with self.assertRaisesRegex(RuntimeError, 'below 50'):
                        k.idle(s, allow_homed=homed_allowed)
        with patch.dict(s['extruder'], temperature=50), self.assertRaisesRegex(RuntimeError, 'Hotend'):
            k.idle(s, allow_homed=True, allow_warm_bed_chamber=True)

    def test_probe_preparation_requires_valid_readings_and_zero_target_and_power(self):
        s = self.ready_status()
        for heater in ('extruder', 'heater_bed', 'heater_generic chamber_heater'):
            for field, value in (('target', 1), ('power', 0.01), ('power', False),
                                 ('temperature', 0), ('temperature', float('inf')),
                                 ('temperature', float('nan')), ('temperature', '30')):
                with self.subTest(heater=heater, field=field, value=value), \
                        patch.dict(s[heater], {field: value}), self.assertRaises(RuntimeError):
                    k.idle(s, allow_homed=True, allow_warm_bed_chamber=True)
            with patch.dict(s[heater], {}, clear=True), self.assertRaises(RuntimeError):
                k.idle(s, allow_homed=True, allow_warm_bed_chamber=True)

    def test_unsafe_print_state(self):
        s = self.ready_status()
        k.idle(s)
        k.idle({**s, 'toolhead': {'homed_axes': 'xyz'}}, allow_homed=True)
        for key, field, value in [('print_stats', 'state', 'printing'), ('pause_resume', 'is_paused', True),
                                  ('extruder', 'target', 200), ('heater_bed', 'temperature', 50),
                                  ('heater_generic chamber_heater', 'power', 1), ('toolhead', 'homed_axes', 'x'),
                                  ('motor_control', 'motor_ready', False), ('mcu cartographer', 'mcu_version', ''),
                                  ('k2_nozzle_video', 'running', True)]:
            with self.assertRaises(RuntimeError):
                k.idle({**s, key: {**s[key], field: value}})
            if key != 'toolhead':
                with self.assertRaises(RuntimeError):
                    k.idle({**s, key: {**s[key], field: value}}, allow_homed=True)


@unittest.skipUnless(os.name == 'posix', 'Printer file locking requires POSIX')
class KernelLockTests(unittest.TestCase):
    def test_verification_allows_status_but_excludes_boot_changes(self):
        with tempfile.NamedTemporaryFile() as file, patch.object(checks, '__file__', file.name), \
                patch.object(k, 'run') as invoke, contextlib.redirect_stderr(io.StringIO()) as errors:
            def during_verify(action, version):
                if action != 'verify':
                    return
                for reader in ('summary', 'status', 'check', 'check-local', 'ota'):
                    self.assertEqual(k.locked_run(reader, version), 0)
                self.assertEqual(errors.getvalue(), '')
                for action_name in ('switch', 'A', 'B', 'install', 'prepare', 'prepare-check',
                                    'unknown'):
                    self.assertEqual(k.locked_run(action_name, version), os.EX_TEMPFAIL)

            invoke.side_effect = during_verify
            self.assertEqual(k.locked_run('verify', '1.1.8.0'), 0)
            self.assertEqual([c.args[0] for c in invoke.call_args_list],
                             ['verify', 'summary', 'status', 'check', 'check-local', 'ota'])
            self.assertIn('Another kernel operation', errors.getvalue())
            self.assertEqual(k.locked_run('switch', '1.1.8.0'), 0)

    def test_writer_blocks_readers_and_only_lock_contention_is_busy(self):
        import fcntl
        with tempfile.NamedTemporaryFile() as file, patch.object(checks, '__file__', file.name), \
                patch.object(k, 'run') as invoke, contextlib.redirect_stderr(io.StringIO()):
            fcntl.flock(file, fcntl.LOCK_EX)
            for action in ('summary', 'status', 'verify', 'switch'):
                self.assertEqual(k.locked_run(action, '1.1.8.0'), os.EX_TEMPFAIL)
            invoke.assert_not_called()
            fcntl.flock(file, fcntl.LOCK_UN)
            invoke.side_effect = BlockingIOError('device error')
            with self.assertRaisesRegex(BlockingIOError, 'device error'):
                k.locked_run('summary', '1.1.8.0')


class MenuTests(unittest.TestCase):
    def test_logged_checks_keep_stdout_and_exit_status_separate(self):
        with tempfile.TemporaryDirectory() as d:
            base = Path(d)
            (base / 'installer').mkdir()
            # Use the real CLI and lock with a synthetic state and action.
            source = (ROOT / 'installer/kernel_slots.py').read_text()
            fixture = """
def run(action, version, mode):
    if action == 'check':
        print('sync_required')
        return
    raise RuntimeError('Test verification failed.')
"""
            (base / 'installer/kernel_slots.py').write_text(
                source.replace('def locked_run(', fixture + '\ndef locked_run('))
            for name in ('kernel_install', 'kernel_progress', 'kernel_sync', 'kernel_probe', 'kernel_recovery', 'probe_environment'):
                (base / 'installer' / (name + '.py')).write_bytes((ROOT / 'installer' / (name + '.py')).read_bytes())
            script = """
. installer/lib/common.sh
. installer/menus/kernel.sh
detect_installed_firmware() { echo 1.1.8.0; }
detect_printer_fw() { detect_installed_firmware; }
detect_installer_commit() { echo 123abcd; }
is_cartographer() { return 0; }
kernel_action check
kernel_action verify
"""
            result = subprocess.run(['sh', '-c', script], text=True, capture_output=True, cwd=ROOT,
                                    env=dict(os.environ, INSTALLER_DIR=d, K2_PRINTER_MODEL='F008',
                                             PRINTER_CFG_DIR=str(base / 'config')))
            self.assertEqual(result.returncode, 1, result.stderr)
            self.assertEqual(result.stdout.splitlines()[0], 'sync_required')
            self.assertNotIn('kernel-check', result.stdout)
            log = (base / 'logs/k2-installer.log').read_text()
            for text in ('kernel-check', 'sync_required', 'exit code 0', 'kernel-verify',
                         'Test verification failed.', 'exit code 1'):
                self.assertIn(text, log)

    def menu(self, path, choices, model='F008', probe='yes', backup='0', check='installed',
             checks=0, header=0, trial=False):
        script = r'''
set -eu
. installer/lib/common.sh
. installer/detect/printer_fw.sh
. installer/menus/workflows.sh
. installer/menus/kernel.sh
INSTALLER_DIR=$PWD
K2_PYTHON=mock_python
mock_python() {
    case "$4" in
        summary|status) echo "kernel $4 $6"; return "$HEADER" ;;
        trial-available) [ "$TRIAL" = True ] ;;
        check) echo checking >&2; [ "$CHECK" != failed ] || return 1; echo "$CHECK" ;;
        check-local) echo installed ;;
        *) echo "kernel $4 $6" ;;
    esac
}
detect_installer_branch() { echo test; }
detect_installer_commit() { echo test123; }
detect_installed_firmware() { echo 1.1.8.0; }
clear() { :; }
ui_heading() { echo "$1"; }
ui_menu_item() { echo "$1. $2 ${3:-}"; }
read_prompt() { read -r "$1"; }
press_enter() { :; }
warn() { echo "$1"; }
c_cyan() { echo "$1"; }
c_green() { echo "$1"; }
c_yellow() { echo "$1"; }
c_dim() { echo "$1"; }
state_installed() { echo INSTALLED; }
state_not_installed() { echo 'NOT INSTALLED'; }
state_available() { :; }
state_destructive() { :; }
is_prtouch_clean() { return 1; }
migration_pending_component_count() { echo 0; }
is_cartographer() { [ "$PROBE" = yes ]; }
has_cartographer_configuration() { [ "$PROBE" != no ]; }
run_logged_install() { echo "logged $*"; return "$BACKUP"; }
menu_review_setup() { echo review-setup; }
menu_maintenance
'''
        with tempfile.TemporaryDirectory() as d:
            result = subprocess.run(['sh', '-c', script], input=choices, text=True, check=True,
                                    cwd=ROOT, capture_output=True, env=dict(os.environ,
                                    K2_PRINTER_MODEL=model, PROBE=probe, BACKUP=backup,
                                    PRINTER_CFG_DIR=d + '/config', CHECK=check, HEADER=str(header),
                                    MIGRATION_STATE_DIR=str(path), TRIAL=str(trial)))
            log = Path(d) / 'logs/k2-installer.log'
            self.history = log.read_text() if log.exists() else ''
        self.assertEqual(result.stderr.count('checking'), checks)
        return result.stdout

    def test_busy_header_and_invalid_boot_state_have_different_warnings(self):
        for header, warnings in [(75, 0), (1, 3)]:
            out = self.menu(ROOT, '8\n5\n0\n0\n0\n', header=header)
            self.assertEqual(out.count('Cannot determine boot state'), warnings)
            self.assertNotIn('kernel switch', out)

    def test_manual_kernel_check_updates_option_one_without_installing_or_switching(self):
        for check, label in [('installed', 'INSTALLED'), ('not_installed', 'NOT INSTALLED'),
                             ('available', 'UPDATE AVAILABLE'), ('new_installer', 'UPDATE AVAILABLE'),
                             ('installed_offline', 'INSTALLED'), ('failed', 'NOT CHECKED'),
                             ('sync_required', 'SYNC REQUIRED'), ('unknown', 'NOT CHECKED'), ('unsupported', 'NOT CHECKED')]:
            out = self.menu(ROOT, '8\n3\n5\n4\n0\n0\n0\n', check=check, checks=1)
            labels = [line.split('custom kernel ')[1] for line in out.splitlines()
                      if '1. Install or update custom kernel' in line]
            self.assertEqual(labels, ['NOT CHECKED', label, label])
            self.assertIn('3. Check for kernel updates', out)
            self.assertIn('kernel-check | firmware 1.1.8.0 | revision test123', self.history)
            self.assertIn('kernel-ota', self.history)
            self.assertNotIn('kernel-summary', self.history)
            if check == 'installed_offline':
                self.assertIn('Could not verify', out)
            if check == 'new_installer':
                self.assertIn('main menu 6', out)
            for call in ('kernel install', 'kernel A', 'kernel B', 'logged'):
                self.assertNotIn(call, out)

    def test_trial_hidden_choice_is_inert_and_pr_touch_uses_stock_mode(self):
        for probe, available in [('no', False), ('partial', True)]:
            out = self.menu(ROOT, '7\n6\n0\n0\n', probe=probe, trial=available)
            self.assertNotIn('Boot custom kernel once', out)
            self.assertNotIn('kernel-trial', self.history)
        out = self.menu(ROOT, '7\n6\n0\n0\n', probe='no', trial=True)
        self.assertIn('kernel trial stock', out)
        self.assertIn('kernel-trial |', self.history)
        self.assertNotIn('trial-available', self.history)

    def test_fresh_existing_and_completed_installations(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d)
            for marker in ('fresh', 'settings-cartographer.zip', 'previous.completed'):
                if marker != 'fresh':
                    (path / marker).write_text('preserve')
                before = {p.name: p.read_bytes() for p in path.iterdir()}
                out = self.menu(path, '8\n3\n0\n0\n', checks=1, trial=True)
                self.assertIn('6. Boot custom kernel once', out)
                self.assertNotIn('kernel trial ', out)
                self.assertIn('8. Kernel and firmware', out)
                self.assertIn('kernel summary', out)
                self.assertIn('2. Switch kernels', out)
                self.assertIn('4. Prepare for Creality firmware update', out)
                self.assertIn('5. Advanced diagnostics', out)
                self.assertNotIn('Select slot A', out)
                self.assertNotIn('kernel switch', out)
                self.assertNotIn('logged', out)
                stock = self.menu(path, '7\n2\n0\n0\n', probe='no')
                self.assertIn('kernel summary stock', stock)
                self.assertIn('kernel switch stock', stock)
                self.assertNotIn('kernel install', stock)
                self.assertNotIn('kernel trial ', stock)
                self.assertEqual(before, {p.name: p.read_bytes() for p in path.iterdir()})
            self.assertNotIn('Kernel and firmware', self.menu(path, '8\n0\n', model='F012'))
            self.assertEqual(self.history, '')
            stock = self.menu(path, '7\n1\n2\n5\n1\n2\n3\n0\n0\n0\n', probe='no')
            self.assertIn('7. Kernel and firmware', stock)
            for call in ('kernel switch stock', 'kernel A stock', 'kernel B stock', 'kernel verify stock'):
                self.assertIn(call, stock)
            for call in ('kernel install', 'kernel prepare', 'logged'):
                self.assertNotIn(call, stock)
            partial = self.menu(path, '7\n1\n2\n0\n0\n', probe='partial')
            self.assertNotIn('kernel switch', partial)
            self.assertNotIn('kernel install', partial)
            self.assertIn('requires a complete Cartographer setup', self.history)

    def test_setup_actions_and_backup_failure(self):
        out = self.menu(ROOT, '8\n1\n4\n5\n4\n5\n6\n0\n0\n0\n')
        self.assertIn('kernel install cartographer', out)
        self.assertNotIn('kernel B', out)
        self.assertIn('logged ota-backup ota_save_before_update', out)
        self.assertIn('kernel ota', out)
        self.assertIn('kernel prepare cartographer', out)
        self.assertIn('review-setup', out)
        for label in ('install', 'check-local', 'prepare-check', 'prepare', 'status', 'ota'):
            self.assertIn('kernel-' + label + ' |', self.history)
        out = self.menu(ROOT, '8\n4\n0\n0\n', backup='1')
        self.assertNotIn('kernel prepare cartographer', out)
        out = self.menu(ROOT, '7\n4\n0\n0\n', probe='no')
        self.assertIn('kernel prepare stock', out)
        self.assertIn('logged ota-backup ota_save_before_update', out)
        self.assertNotIn('kernel switch', out)
