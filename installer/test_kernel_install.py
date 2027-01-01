"""Exercise the partition writer with disposable files. No printer access."""
import contextlib
import io
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import kernel_install as w
import kernel_slots as k


class WriterTests(unittest.TestCase):
    def setUp(self):
        self.stack = contextlib.ExitStack()
        self.addCleanup(self.stack.close)
        self.stack.enter_context(contextlib.redirect_stdout(io.StringIO()))
        self.base = Path(self.stack.enter_context(tempfile.TemporaryDirectory()))
        self.old = b'A' * 512
        self.new = b'B' * 512
        self.hash = w.sha(self.old)
        self.backup = self.base / ('k2-bootB-%s.img' % self.hash)
        self.device = self.stack.enter_context(tempfile.TemporaryFile())
        self.device.write(self.old)
        self.stack.enter_context(patch.multiple(
            w, SIZE=512, UDISK=self.base, IMAGE=self.base / 'test.img',
            IMAGE_SIZE=100, IMAGE_HASH=w.sha(self.new[:100])))

    def contents(self):
        self.device.seek(0)
        return self.device.read()

    def update(self, recheck=lambda: None):
        w.replace(self.device, self.hash, self.new, recheck)

    def test_source_hash_length_and_zero_padding(self):
        expected = self.new[:100].ljust(512, b'\0')
        with self.assertRaisesRegex(RuntimeError, 'Copy'):
            w.load_image(w.sha(expected))
        for bad in (self.old[:100], self.new[:99], self.new):
            w.IMAGE.write_bytes(bad)
            with self.assertRaises(RuntimeError):
                w.load_image(w.sha(expected))
        w.IMAGE.write_bytes(self.new[:100])
        self.assertEqual(w.load_image(w.sha(expected)), expected)
        with self.assertRaisesRegex(RuntimeError, 'Padded'):
            w.load_image(self.hash)

    def test_backup_before_write_and_reuse(self):
        def check():
            self.assertEqual(self.backup.read_bytes(), self.old)
            self.assertEqual(self.contents(), self.old)

        self.update(check)
        self.assertEqual(self.contents(), self.new)
        self.assertEqual(self.backup.read_bytes(), self.old)
        with self.assertRaisesRegex(RuntimeError, 'changed'):
            self.update()
        self.device.seek(0)
        self.device.write(self.old)
        self.update(check)
        self.assertEqual(self.contents(), self.new)

    def test_bad_backup_and_symlinks_never_overwritten(self):
        self.backup.write_bytes(self.new)
        with self.assertRaises(RuntimeError):
            self.update()
        self.assertEqual(self.backup.read_bytes(), self.new)
        self.backup.unlink()
        w.IMAGE.write_bytes(self.old)
        self.backup.symlink_to(w.IMAGE)
        with self.assertRaises(OSError):
            self.update()
        self.assertEqual(self.contents(), self.old)
        self.assertTrue(self.backup.is_symlink())

    def test_recheck_failure_and_regular_device_never_write(self):
        with self.assertRaisesRegex(RuntimeError, 'changed'):
            self.update(lambda: self.reject())
        self.assertEqual(self.contents(), self.old)
        with patch.object(w, 'check_storage'), patch.object(w, 'DEVICE', self.backup):
            with self.assertRaisesRegex(RuntimeError, 'Wrong bootB'):
                w.flash(self.hash, self.new, lambda: None)
        self.assertEqual(self.backup.read_bytes(), self.old)

    def reject(self):
        raise RuntimeError('changed')

    def test_readback_failure_restores_original_and_verifies_it(self):
        read = self.device.read
        calls = []

        def faulty_read(size):
            result = read(size)
            calls.append(result)
            return b'bad' if len(calls) == 2 else result

        with patch.object(self.device, 'read', side_effect=faulty_read):
            with self.assertRaisesRegex(RuntimeError, 'restored and verified'):
                self.update()
        self.assertEqual(calls, [self.old, self.new, self.old])
        self.assertEqual(self.contents(), self.old)

    def test_short_write_then_failed_recovery_preserves_backup(self):
        with patch.object(self.device, 'write', return_value=4) as write:
            with self.assertRaisesRegex(RuntimeError, 'restore failed'):
                self.update()
        self.assertEqual(write.call_count, 2)
        self.assertEqual(self.backup.read_bytes(), self.old)

    def test_launcher_bound_to_local_probe_without_serial_in_source(self):
        cfg = self.base / 'cartographer.cfg'
        cfg.write_text('[mcu cartographer]\nserial: /dev/cartographer\n')
        for name, value in [('serial', 'example-local-identity'), ('product', 'stm32g431xx'),
                            ('idVendor', '1d50'), ('idProduct', '614e')]:
            (self.base / name).write_text(value + '\n')
        route = self.base / 'launcher'
        with patch.multiple(k.launcher, PROBE=str(self.base), CONFIG=str(cfg)), \
                patch.object(k.launcher, 'identify'), patch.object(k, 'ROUTE', route):
            source = k.launcher_image()
            self.assertNotIn(b'example-local-identity', source)
            self.assertNotIn(b'@SERIAL@', source)
            self.assertNotIn(b'@CONFIG@', source)
            compile(source, 'probe', 'exec')
            w.store_once(route, source, 0o755)
            k.check_launcher()
            (self.base / 'serial').write_text('different\n')
            with self.assertRaisesRegex(RuntimeError, 'mismatch'):
                k.check_launcher()
            (self.base / 'idVendor').write_text('wrong\n')
            with self.assertRaisesRegex(RuntimeError, 'USB'):
                k.launcher_image()
            self.assertTrue(os.access(route, os.X_OK))
