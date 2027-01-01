"""In-memory and temporary file tests. No eMMC or printer connections."""
from contextlib import ExitStack, nullcontext, redirect_stderr
import io
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import kernel_install as writer
import kernel_sync as sync


class SyncTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.base = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        self.old = {n: bytes([n]) * (512 if n < 6 else 262144) for n in (4, 5, 6, 7)}
        self.hashes = {n: writer.sha(data) for n, data in self.old.items()}
        self.image = b'z' * 512
        self.log = stack.enter_context(redirect_stderr(io.StringIO()))
        stack.enter_context(patch.multiple(writer, UDISK=self.base,
                                           SIZES={n: len(data) for n, data in self.old.items()}))
        stack.enter_context(patch.object(writer, 'check_storage'))
        stack.enter_context(patch.object(writer, 'open_partition', side_effect=self.open))

    def reset(self):
        self.files = {}
        for n, data in self.old.items():
            file = tempfile.TemporaryFile()
            self.addCleanup(file.close)
            file.write(data)
            file.getvalue = lambda f=file: (f.seek(0), f.read())[1]
            self.files[n] = file
        self.writable = []

    def open(self, n, writable=False):
        if writable:
            self.writable.append(n)
        return nullcontext(self.files[n])

    def test_both_directions_and_matching_kernel_skip(self):
        for active, other in [('A', 'B'), ('B', 'A')]:
            source, (boot, root) = writer.SLOTS[active], writer.SLOTS[other]
            for keep in (True, False):
                self.reset()
                expected = self.hashes[boot] if keep else writer.sha(self.image)
                sync.install_pair(active, self.hashes, None if keep else self.image, expected, lambda: None)
                self.assertEqual(self.writable, [root] if keep else [root, boot])
                self.assertEqual(self.files[root].getvalue(), self.old[source[1]])
                self.assertEqual(self.files[boot].getvalue(), self.old[boot] if keep else self.image)
                for n in source:
                    self.assertEqual(self.files[n].getvalue(), self.old[n])
                for n in self.writable:
                    backup = self.base / ('k2-p%d-%s.img' % (n, self.hashes[n]))
                    self.assertEqual(backup.read_bytes(), self.old[n])
                self.assertIn('Verify p%d' % root, self.log.getvalue())

    def test_bad_backup_or_changed_destination_never_written(self):
        self.reset()
        self.files[6] = io.BytesIO(b'changed')
        with self.assertRaises(RuntimeError):
            sync.install_pair('B', self.hashes, self.image, writer.sha(self.image), lambda: None)
        self.assertEqual(self.files[6].getvalue(), b'changed')
        self.reset()
        path = self.base / ('k2-p6-%s.img' % self.hashes[6])
        path.write_bytes(b'bad')
        with self.assertRaises(RuntimeError):
            sync.install_pair('B', self.hashes, self.image, writer.sha(self.image), lambda: None)
        self.assertEqual(self.files[6].getvalue(), self.old[6])
        self.assertEqual(path.read_bytes(), b'bad')

    def test_corruption_restores_both_and_retry_reuses_backups(self):
        self.reset()
        real = sync.transfer

        def corrupt(src, dst, size, expected, label):
            real(src, dst, size, expected, label)
            if label == 'Write custom p4':
                dst.seek(0)
                dst.write(b'bad')

        with patch.object(sync, 'transfer', side_effect=corrupt), self.assertRaisesRegex(
                RuntimeError, 'restored and verified'):
            sync.install_pair('B', self.hashes, self.image, writer.sha(self.image), lambda: None)
        self.assertEqual({n: d.getvalue() for n, d in self.files.items()}, self.old)
        sync.install_pair('B', self.hashes, self.image, writer.sha(self.image), lambda: None)
        self.assertEqual(self.files[6].getvalue(), self.old[7])

    def test_no_writes_without_space_or_stable_guard(self):
        self.reset()

        def changed():
            raise RuntimeError('printer changed')

        with patch.object(sync.shutil, 'disk_usage') as usage:
            usage.return_value.free = 0
            with self.assertRaisesRegex(RuntimeError, 'space'):
                sync.install_pair('A', self.hashes, self.image, writer.sha(self.image), changed)
        self.assertEqual(self.writable, [])
        with self.assertRaisesRegex(RuntimeError, 'printer changed'):
            sync.install_pair('A', self.hashes, self.image, writer.sha(self.image), changed)
        self.assertEqual({n: d.getvalue() for n, d in self.files.items()}, self.old)

    def test_layout_checks_extended_p14_mount_and_busy_target(self):
        # Restore real checker in a synthetic sysfs tree.
        for n, start in writer.START.items():
            node = self.base / ('mmcblk0p%d' % n)
            node.mkdir()
            (node / 'start').write_text(str(start))
            (node / 'size').write_text(str(writer.SIZES[n] // 512))
            (node / 'dev').write_text('179:%d' % n)
            (node / 'holders').mkdir()
        shared = self.base / 'mmcblk0p14'
        shared.mkdir()
        (shared / 'partition').write_text('14')
        (shared / 'dev').write_text('259:6')
        mount = '1 0 259:6 / %s rw\n2 0 179:7 / /rom ro\n' % self.base
        read = Path.read_text
        with patch.object(writer, 'BLOCK', self.base), patch.object(
                Path, 'read_text', lambda p: mount if str(p) == '/proc/self/mountinfo' else read(p)):
            check_storage('A')
            with self.assertRaisesRegex(RuntimeError, 'Busy'):
                check_storage('B')
            (shared / 'dev').write_text('259:5')
            with self.assertRaisesRegex(RuntimeError, 'p14'):
                check_storage('A')


check_storage = writer.check_storage
