"""Exercise the partition writer with disposable files. No printer access."""
import contextlib
import io
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from urllib.request import Request

import kernel_install as w
import kernel_progress as progress
import kernel_slots as k


class ProgressTests(unittest.TestCase):
    def test_transcript_preserves_interactive_progress_and_excludes_input(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / 'k2-installer.log'
            terminal, errors = io.StringIO(), io.StringIO()
            errors.isatty = lambda: True
            with patch.dict(os.environ, K2_KERNEL_LOG=str(path)), \
                    patch('sys.stdin', io.StringIO('private reply\n')), \
                    contextlib.redirect_stdout(terminal), contextlib.redirect_stderr(errors), \
                    progress.transcript():
                self.assertEqual(input('Confirm switch? '), 'private reply')
                print('Cancelled. No boot changes.')
                list(progress.track_blocks('Verify p6', 2, [b'a', b'b']))
                progress.report('Stopped. Test failure.')
            self.assertIn('\r', errors.getvalue())
            self.assertIn('Confirm switch?', terminal.getvalue())
            history = path.read_bytes()
            self.assertNotIn(b'private reply', history)
            self.assertNotIn(b'\r', history)
            self.assertEqual(history.count(b'Verify p6'), 1)
            for text in (b'Confirm switch?', b'Cancelled.', b'100%', b'Stopped. Test failure.'):
                self.assertIn(text, history)

    def test_log_failures_do_not_interrupt_or_repeat_work(self):
        with tempfile.TemporaryDirectory() as d:
            for path in (d, '/dev/full'):
                if not Path(path).exists():
                    continue
                out = io.StringIO()
                with patch.dict(os.environ, K2_KERNEL_LOG=path), contextlib.redirect_stdout(out), \
                        contextlib.redirect_stderr(io.StringIO()), progress.transcript():
                    print('Verified.')
                self.assertEqual(out.getvalue(), 'Verified.\n')

    def test_root_hash_and_log_milestones_are_separate_from_menu_output(self):
        data = bytes(range(256)) * 1200
        result, log = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(result), contextlib.redirect_stderr(log), \
                patch.object(k, 'MIB', 1024), patch.object(progress, 'MIB', 1024):
            for n in (6, 7):
                self.assertEqual(k.digest(k.part(n), lambda *_: io.BytesIO(data)), w.sha(data))
        self.assertEqual(result.getvalue(), '')
        self.assertIn('Reading root A (p6)', log.getvalue())
        self.assertIn('Reading root B (p7)', log.getvalue())
        self.assertNotIn('\r', log.getvalue())
        self.assertEqual(log.getvalue().count('100%  300/300 MiB'), 2)

    def test_terminal_updates_in_place_after_consumption_and_throttles(self):
        console = io.StringIO()
        console.isatty = lambda: True
        with contextlib.redirect_stderr(console), patch.object(
                progress.time, 'monotonic', side_effect=[0, .05, .5, .55, .6, 1]):
            blocks = progress.track_blocks('Copy', 4 * progress.MIB, [bytes(progress.MIB)] * 4)
            next(blocks)
            self.assertNotIn('25%', console.getvalue())
            self.assertEqual(len(list(blocks)), 3)
        lines = console.getvalue().splitlines()
        self.assertEqual(len(lines), 3)
        self.assertIn('50%    2/4 MiB', lines[1])
        self.assertTrue(console.getvalue().endswith('100%    4/4 MiB  1s\n'))
        self.assertEqual(console.getvalue().count('\r'), 2)

    def test_truncated_or_oversized_stream_never_reports_completion(self):
        for blocks in ([b'a'], [b'ab', b'c']):
            log = io.StringIO()
            with contextlib.redirect_stderr(log), self.assertRaises(RuntimeError):
                list(progress.track_blocks('Copy', 2, blocks))
            self.assertNotIn('100%', log.getvalue())

    def test_backup_handles_ssh_output_failure_and_existing_backup(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'boot.img'
            data = bytes(progress.MIB * 2)
            with patch.object(progress.sys, 'stderr') as output:
                output.write.side_effect = BrokenPipeError()
                w.store_once(path, data, 0o600)
            self.assertEqual(path.read_bytes(), data)
            log = io.StringIO()
            with contextlib.redirect_stderr(log):
                w.store_once(path, data, 0o600)
            self.assertNotIn('Flushing backup', log.getvalue())
            self.assertIn('Checking backup', log.getvalue())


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
            w, SIZE=512, UDISK=self.base, IMAGE=self.base / w.IMAGE.name,
            IMAGE_SIZE=100, IMAGE_HASH=w.sha(self.new[:100]),
            LEGACY_PADDED=w.sha(self.new[:100].ljust(512, b'\0')),
            DUAL_SIZE=100, DUAL_HASH=w.sha(self.old[:100]),
            DUAL_PADDED=w.sha(self.old[:100].ljust(512, b'\0'))))
        self.opener = self.stack.enter_context(patch.object(w, 'build_opener')).return_value

    def response(self, data, status=200, length=None):
        stream = io.BytesIO(data)
        stream.status = status
        stream.headers = {} if length is None else {'Content-Length': str(length)}
        self.opener.open.return_value = stream
        return stream

    def contents(self):
        self.device.seek(0)
        return self.device.read()

    def update(self, recheck=lambda: None):
        w.replace(self.device, self.hash, self.new, recheck)

    def test_source_hash_length_and_zero_padding(self):
        expected = self.new[:100].ljust(512, b'\0')
        for bad in (self.old[:100], self.new[:99], self.new):
            w.IMAGE.write_bytes(bad)
            with self.assertRaises(RuntimeError):
                w.load_image(w.sha(expected))
        w.IMAGE.write_bytes(self.new[:100])
        self.assertEqual(w.load_image(w.sha(expected)), expected)
        with patch.object(w, 'LEGACY_PADDED', self.hash), self.assertRaisesRegex(RuntimeError, 'Padded'):
            w.load_image(self.hash)
        self.opener.open.assert_not_called()

    def test_missing_local_file_fetches_only_selected_image_and_reports_progress(self):
        for pin, name, data in [(w.LEGACY_PADDED, 'k2-plus-1.1.8.0-8ms.img', self.new[:100]),
                                (w.DUAL_PADDED, 'k2-plus-dual-8ms.img', self.old[:100])]:
            self.opener.open.reset_mock()
            stream = self.response(data, length=100)
            log = io.StringIO()
            with contextlib.redirect_stderr(log):
                self.assertEqual(w.load_image(pin), data.ljust(512, b'\0'))
            self.opener.open.assert_called_once_with(w.RELEASE + name, timeout=30)
            self.assertTrue(stream.closed)
            self.assertIn('100%', log.getvalue())
            self.assertIn('padded boot SHA-256', log.getvalue())
            self.assertEqual(list(self.base.iterdir()), [])

    def test_wrong_image_bad_response_and_interrupted_download_leave_no_files(self):
        with self.assertRaisesRegex(RuntimeError, 'No pinned release'):
            w.load_image(self.hash)
        self.opener.open.assert_not_called()
        for data, status, length in [(self.new[:100], 200, 100), (self.old[:99], 200, None),
                                     (self.old[:101], 200, None), (self.old[:100], 206, 100),
                                     (self.old[:100], 200, 999)]:
            stream = self.response(data, status, length)
            with self.assertRaises(RuntimeError):
                w.load_image(w.DUAL_PADDED)
            self.assertTrue(stream.closed)
        self.opener.open.side_effect = [w.HTTPError('https://github.com', 404, 'missing', {}, None),
                                        TimeoutError(), w.HTTPException()]
        for message in ('404', 'interrupted', 'interrupted'):
            with self.assertRaisesRegex(RuntimeError, message):
                w.load_image(w.DUAL_PADDED)
        self.assertEqual(list(self.base.iterdir()), [])

    def test_github_asset_redirect_requires_known_https_host(self):
        redirect = w.ReleaseRedirect()
        request = Request(w.RELEASE + 'k2-plus-dual-8ms.img')
        url = 'https://release-assets.githubusercontent.com/test'
        self.assertEqual(redirect.redirect_request(request, None, 302, '', {}, url).full_url, url)
        for bad in ('http://github.com/test', 'https://github.com.example.org/test', 'file:///tmp/x'):
            with self.assertRaisesRegex(RuntimeError, 'redirect'):
                redirect.redirect_request(request, None, 302, '', {}, bad)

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
            with self.assertRaisesRegex(RuntimeError, 'Wrong block device'):
                w.flash(self.hash, self.new, lambda: None, 'B')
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
            for slot, root in [('A', '6'), ('B', '7')]:
                with patch.dict(k.DUAL_ROUTES, {slot: self.base / ('probe-' + root)}):
                    dual = k.launcher_image(slot, k.DUAL)
                    namespace = {'__name__': 'fixture'}
                    exec(compile(dual, 'launcher', 'exec'), namespace)
                    self.assertEqual(namespace['CUSTOM_ROOT'], root)
                    self.assertTrue(namespace['DUAL'])
                    self.assertEqual(namespace['SELF'], str(k.BIN / ('k2-kernel-dual-p' + root)))
                    w.store_once(k.DUAL_ROUTES[slot], dual, 0o755)
                    k.check_launcher(slot, k.DUAL)
            (self.base / 'serial').write_text('different\n')
            with self.assertRaisesRegex(RuntimeError, 'mismatch'):
                k.check_launcher()
            (self.base / 'idVendor').write_text('wrong\n')
            with self.assertRaisesRegex(RuntimeError, 'USB'):
                k.launcher_image()
            self.assertTrue(os.access(route, os.X_OK))
