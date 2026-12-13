"""Exercise the normal installer with local files and simulated services."""
import errno
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

import activate
import configure_device


class ActivationTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.home = Path(directory.name)
        self.web = self.home / 'www'
        self.web.mkdir()
        (self.web / 'index.html').write_text('factory')
        self.ui = self.home / 'fluidd'
        self.stage = self.home / 'stage'
        self.stage.mkdir()
        (self.stage / 'index.html').write_text('<div id="app">current</div>')
        (self.stage / '.version').write_text(activate.download_build.STABLE_BUILD['version'])
        self.config = self.home / 'printer_data/config'
        self.config.mkdir(parents=True)
        self.main = self.config / 'moonraker.conf'
        self.main.write_bytes(b'[server]\n# keep my settings\n')
        self.layout = self.home / 'printer_data/database/layout'
        self.layout.parent.mkdir()
        self.layout.write_bytes(b'custom dashboard')
        self.bridge = self.home / 'moonraker/moonraker/components/k2_device.py'
        self.bridge.parent.mkdir(parents=True)
        services = patch.object(activate, 'restart')
        self.restart = services.start()
        self.addCleanup(services.stop)
        if os.name == 'nt':
            # Windows may disallow creating links. Stand in for the web link
            # only. The real stage, UI, backups and configs are still swapped.
            link = patch.object(Path, 'symlink_to', autospec=True,
                                side_effect=lambda path, *a, **kw: path.touch())
            link.start()
            self.addCleanup(link.stop)

    def install(self, failure=None):
        with patch.object(activate, 'verify_started', side_effect=failure):
            activate.activate(self.home, self.web, self.stage, None, True, False)

    def refuse_factory_rename(self, error=errno.EXDEV):
        rename = Path.rename

        def overlay_rename(path, target):
            if path == self.web:
                raise OSError(error, os.strerror(error))
            return rename(path, target)

        return patch.object(Path, 'rename', overlay_rename)

    def test_overlay_factory_backup_and_rollback(self):
        factory = self.web.with_name('fluidd.before-k2-cards')
        (self.web / 'assets').mkdir()
        (self.web / 'assets/app.js').write_bytes(b'original')
        (self.web / '.version').write_text('v1.0.0')
        with self.refuse_factory_rename():
            with self.assertRaisesRegex(ValueError, 'offline'):
                self.install(ValueError('offline'))
            self.assertFalse(factory.exists())
            self.assertEqual((self.web / 'assets/app.js').read_bytes(), b'original')
            self.assertFalse(self.bridge.exists())
            self.install()
        self.assertEqual((factory / 'index.html').read_text(), 'factory')
        self.assertEqual((factory / 'assets/app.js').read_bytes(), b'original')
        self.assertEqual((factory / '.version').read_text(), 'v1.0.0')
        self.assertTrue(self.bridge.is_file())

    def test_overlay_copy_failure_keeps_stock_and_allows_retry(self):
        def incomplete(src, dst, **kwargs):
            Path(dst).mkdir()
            (Path(dst) / 'index.html').write_text('incomplete')
            raise OSError(errno.ENOSPC, 'full')

        before = self.main.read_bytes()
        with self.refuse_factory_rename():
            with patch.object(activate.shutil, 'copytree', side_effect=incomplete):
                with self.assertRaisesRegex(OSError, 'full'):
                    self.install()
            self.assertEqual((self.web / 'index.html').read_text(), 'factory')
            self.assertFalse(self.web.with_name('fluidd.before-k2-cards').exists())
            self.assertEqual(self.main.read_bytes(), before)
            self.assertFalse(self.bridge.exists())
            self.assertFalse(self.ui.exists())
            self.restart.assert_not_called()
            self.install()

    def test_overlay_interrupted_removal_restores_missing_files(self):
        assets = self.web / 'assets'
        assets.mkdir()
        (assets / 'app.js').write_bytes(b'original')
        if os.name != 'nt':
            (self.web / 'latest').symlink_to('assets/app.js')
        remove = activate.shutil.rmtree

        def interrupted(path, *args, **kwargs):
            if Path(path) == self.web:
                (assets / 'app.js').unlink()
                raise OSError(errno.EIO, 'interrupted')
            return remove(path, *args, **kwargs)

        with self.refuse_factory_rename(), patch.object(activate.shutil, 'rmtree', interrupted):
            with self.assertRaisesRegex(OSError, 'interrupted'):
                self.install()
        self.assertEqual((assets / 'app.js').read_bytes(), b'original')
        self.assertEqual((self.web / 'index.html').read_text(), 'factory')
        if os.name != 'nt':
            self.assertEqual(os.readlink(self.web / 'latest'), 'assets/app.js')
        self.assertFalse(self.web.with_name('fluidd.before-k2-cards').exists())
        self.assertFalse(self.bridge.exists())
        self.restart.assert_not_called()

    def test_factory_permission_error_does_not_fall_back_to_copy(self):
        with self.refuse_factory_rename(errno.EACCES), patch.object(activate.shutil, 'copytree') as copy:
            with self.assertRaises(PermissionError):
                self.install()
            copy.assert_not_called()
        self.assertEqual((self.web / 'index.html').read_text(), 'factory')

    def test_fresh_install_preserves_factory_ui_and_settings(self):
        self.install()
        self.assertEqual((self.home / 'fluidd.before-k2-cards/index.html').read_text(), 'factory')
        self.assertTrue(self.bridge.is_file())
        self.assertEqual(self.main.read_text().count('[include k2_device.conf]'), 1)
        self.assertEqual(self.main.read_text().count('[include updates/fluidd.cfg]'), 1)
        self.assertIn('# keep my settings', self.main.read_text())
        self.assertEqual(self.layout.read_bytes(), b'custom dashboard')

    def test_fresh_failure_restores_factory_and_removes_new_files(self):
        before = self.main.read_bytes()
        with self.assertRaisesRegex(ValueError, 'offline'):
            self.install(ValueError('offline'))
        self.assertEqual((self.web / 'index.html').read_text(), 'factory')
        self.assertEqual(self.main.read_bytes(), before)
        for path in (self.bridge, self.ui, self.config / 'updates/fluidd.cfg',
                     self.config / 'k2_device.conf'):
            self.assertFalse(path.exists())

    def test_failed_upgrade_restores_immediately_previous_pair_and_config(self):
        self.web.joinpath('index.html').unlink()
        self.web.rmdir()
        self.ui.mkdir()
        (self.ui / 'index.html').write_text('previous')
        (self.home / 'fluidd.before-k2-cards').mkdir()
        self.bridge.write_bytes(b'"""K2 native device cards, previous"""\n')
        updater = self.config / 'updates/fluidd.cfg'
        updater.parent.mkdir()
        updater.write_bytes(b'# existing config\n')
        before = {p: p.read_bytes() for p in (self.bridge, self.main, self.layout, updater)}
        with self.assertRaisesRegex(ValueError, 'offline'):
            self.install(ValueError('offline'))
        self.assertEqual((self.ui / 'index.html').read_text(), 'previous')
        for path, data in before.items():
            self.assertEqual(path.read_bytes(), data)
        self.assertEqual(self.restart.call_count, 4)

    def test_activation_verifier_rejects_old_bridge_or_wrong_web_root(self):
        for state, page in [({}, 'current'), ({'can_scan': False}, 'old')]:
            response = {'result': dict(fans={}, slots=[], **state)}
            opener = Mock()
            opener.open.side_effect = [io.BytesIO(json.dumps(response).encode()),
                                       io.BytesIO(f'<div id="app">{page}</div>'.encode())]
            with patch.object(configure_device.urllib.request, 'build_opener', return_value=opener):
                with self.assertRaises(ValueError):
                    configure_device.verify_live(self.stage)
