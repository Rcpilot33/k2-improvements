"""Synthetic F008 fixtures. Never access live printer services or devices."""
import contextlib
import io
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch
import zipfile

import stock_probe as app
import probe_profiles as profiles
import stock_probe_plan as plan
import stock_probe_store as store


HEADER = '# F008\n# Version: v1\n'
MOTION = '[stepper_y]\nposition_min: -3\n[stepper_z]\na: b\n[stepper_z1]\nc: d\n'
PROBE = '[prtouch_v3]\nz_offset: 0.0\npres_swap_pin: PA1\n'
BED = '[bed_mesh]\nmesh_min: 7,7\n[z_tilt]\na: b\n'
PRINTER = (HEADER + MOTION + BED + '[include custom/main.cfg]\n'
           '#*# <---------------------- SAVE_CONFIG ---------------------->\n'
           '#*# [cartographer touch_model default]\n#*# a = b\n#*# [bed_mesh default]\n'
           '#*# points = 1,2\n#*# [input_shaper]\n#*# shaper_freq_x = 39.5\n'
           '#*# [heater_bed]\n#*# pid_kp = 23\n')
TEMPLATE = HEADER + MOTION + PROBE + BED
OVERRIDES = ('[bed_mesh]\nmesh_min: 1,2\nprobe_count: 50,50\n[cartographer scan]\nmodel: default\n'
             '[stepper_y]\n# cartographer-offset-setup: stock\nposition_min: -6\n'
             '[gcode_macro _START_PRINT_VARS]\nvariable_offset_PETG_HS: -0.014 # custom\n'
             'variable_offset_HYPER_PLA: 0.013\nvariable_bed_mesh_soak: 8\ngcode:\n'
             '[gcode_macro _M191_VARS]\nvariable_bed_assist_bed_target: 111\ngcode:\n')
MAIN = ('[include cartographer.cfg]\n#[include k2_prtouch_safe_xy.cfg]\n'
        '[include start_print.cfg]\n[include overrides.cfg]\n')
BASELINE = 'firmware=1.1.8.0\nsetup=cartographer\nstate=verified\n'
VERSION = '1.1.8.0'
INFO = ('A', 'A', app.kernel.STOCK_NOTES[VERSION])


class Conversion(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        device = patch.object(app, 'printer_id', return_value='printer')
        device.start()
        self.addCleanup(device.stop)
        for field, value in (('idVendor', '1d50'), ('idProduct', '614e'),
                             ('product', 'stm32g431xx'), ('serial', 'test-scanner')):
            self.put('sys/bus/usb/devices/1-2/' + field, value)
        self.store = store.Store(self.root)
        self.plan = plan.Plan(self.root)
        self.put(store.BASELINE, BASELINE)
        self.link(plan.CUSTOM + 'start_print.cfg', plan.SAFE + 'start_print.cfg')
        self.put(plan.PRINTER, PRINTER)
        self.put('rom/usr/share/klipper/config/F008_test/printer.cfg', TEMPLATE)
        self.put(plan.CUSTOM + 'main.cfg', MAIN)
        self.put(plan.CUSTOM + 'overrides.cfg', OVERRIDES)
        self.put(plan.CUSTOM + 'cartographer.cfg', '[mcu cartographer]\nserial: /dev/cartographer\n[cartographer]\n')
        self.put(plan.CFG + 'moonraker.conf', '[server]\n[include updates/cartographer.cfg]\n')
        self.put(plan.CFG + 'updates/cartographer.cfg', '[update_manager cartographer]\n')
        self.put('etc/init.d/klipper', 'managed')
        self.put(plan.EXTRAS + 'cartographer.py',
                 "import sys\nsys.path.insert(0, '/mnt/UDISK/root/cartographer3d-plugin/src')\nfrom cartographer.extra import *\n")
        for filename in ('mcu.py', 'serialhdl.py', 'clocksync.py', 'extras/homing.py',
                         'extras/bed_mesh.py', 'extras/temperature_mcu.py'):
            self.put('rom/' + plan.KLIPPY + filename, 'stock')
            self.link(plan.KLIPPY + filename, plan.CARTO + 'patches/' + Path(filename).name)
        for filename in ('prtouch_v3.py', 'prtouch_v3_wrapper.cpython-39.so', 'probe.py'):
            self.put('rom/' + plan.EXTRAS + filename, 'factory')
            self.put(plan.EXTRAS + filename, 'factory')
        self.link('mnt/UDISK/bin/usb_bridge_new', plan.CARTO + 'usb_bridge_new')
        self.link('mnt/UDISK/bin/cartographer.sh', plan.CARTO + 'cartographer.sh')
        for path in ('etc/init.d/cartographer', 'opt/etc/init.d/S50cartographer'):
            self.link(path, plan.CARTO + 'cartographer.init')
        output = contextlib.redirect_stdout(io.StringIO())
        output.__enter__()
        self.addCleanup(output.__exit__, None, None, None)

    def put(self, name, contents):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(contents)
        return path

    def link(self, name, target):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.symlink_to(plan.CHECKOUT + '/' + target)

    def stage(self):
        changes = self.plan.build()
        self.store.create(changes, VERSION, 'A', 'boot1')
        return changes

    def test_existing_setup_backups_and_rollback(self):
        prior = self.put(store.STATE + '/updater/completed-migrations', 'nozzle-usb-cartographer-boot-dependencies-v2')
        self.put(plan.CUSTOM + 'prtouch_v3.cfg', 'stale')
        self.put(plan.CUSTOM + 'kamp_settings.cfg', 'custom')
        self.put(plan.KLIPPY + 'mcu.pyc', 'cached')
        changes = self.stage()
        self.store.apply()
        self.store.check(changes, 1)
        text = self.plan.text(plan.PRINTER)
        self.assertIn(PROBE.rstrip(), text)
        self.assertNotIn('cartographer', text)
        self.assertNotIn('bed_mesh default', text)
        self.assertIn('shaper_freq_x = 39.5', text)
        self.assertIn('pid_kp = 23', text)
        self.assertIn('[include k2_prtouch_safe_xy.cfg]', self.plan.text(plan.CUSTOM + 'main.cfg').splitlines())
        overrides = self.plan.text(plan.CUSTOM + 'overrides.cfg')
        for value in ('PETG_HS: 0 # custom', 'HYPER_PLA: 0\n', 'bed_target: 111', 'mesh_soak: 8', '19, 19'):
            self.assertIn(value, overrides)
        self.assertNotIn('mesh_min', overrides)
        self.assertFalse((self.root / plan.KLIPPY / 'mcu.pyc').exists())
        self.assertEqual(self.plan.text(plan.CUSTOM + 'kamp_settings.cfg'), 'custom')
        self.assertFalse(any('3do' in key or 'nozzle' in key for key in changes))
        self.assertEqual(prior.read_text(), 'nozzle-usb-cartographer-boot-dependencies-v2')
        self.assertEqual(self.plan.text(store.BASELINE), BASELINE)
        self.store.rollback('boot2')
        self.store.check(changes, 0)
        self.assertEqual(plan.Plan(self.root).build(), changes)
        self.store.archive()
        self.assertFalse(self.store.pending.exists())
        self.stage()

    def test_interrupted_move_and_interrupted_recovery(self):
        changes = self.stage()
        store.replace(self.root / plan.PRINTER, store.BLOCK)
        store.replace(self.root / plan.KLIPPY / 'mcu.py', changes[plan.KLIPPY + 'mcu.py'][1])
        with self.assertRaises(ValueError):
            self.store.create(changes, VERSION, 'A', 'boot1')
        self.store.phase('restoring')
        self.store.rollback('boot2')
        self.store.check(changes, 0)
        self.assertEqual(self.store.load()[1], 'cartographer boot2')

    def test_camera_power_dependency_removed_and_restored(self):
        guard = plan.CUSTOM + 'k2_nozzle_camera_guard.cfg'
        self.put(guard, '# k2-improvements: nozzle-camera replacement\n# usb_power_hold: 1\n')
        power = 'usr/bin/nozzle_cam_power.sh'
        self.put(power, (plan.REPO / plan.USB / 'nozzle-power.sh').read_text())
        self.put('rom/' + power, 'factory')
        self.put(power + '.k2-factory', 'factory')
        init = 'etc/init.d/k2-nozzle-usb'
        self.put(init, (plan.REPO / plan.USB / 'nozzle-usb.init').read_text())
        boot = self.root / 'etc/rc.d/S53k2-nozzle-usb'
        boot.parent.mkdir()
        boot.symlink_to('/' + init)
        service = 'etc/init.d/klipper'
        original = (plan.REPO / 'features/better-init/klipper.init').read_text()
        path = self.put(service, original)
        self.put(service, plan.klipper_boot_plan(path, True))
        changes = self.stage()
        self.store.apply()
        self.assertIn('usb_power_hold: 0', self.plan.text(guard))
        self.assertEqual(self.plan.text(service), original)
        self.assertEqual(self.plan.text(power), 'factory')
        self.assertFalse(boot.is_symlink())
        self.store.rollback('boot2')
        self.store.check(changes, 0)
        self.put(power, 'unrelated change')
        with self.assertRaisesRegex(ValueError, 'Unrecognized nozzle'):
            self.plan.build()

    def test_failed_write_reverses_and_remains_pending(self):
        changes = self.stage()
        with patch.object(store, 'clear_cache', side_effect=[OSError('disk')] + [None] * 30):
            with self.assertRaisesRegex(OSError, 'disk'):
                self.store.apply()
        self.store.check(changes, 0)
        self.assertEqual(self.store.load()[1], 'cartographer boot1')

    def test_rollback_never_overwrites_edits(self):
        self.stage()
        self.store.apply()
        file = self.put(plan.CUSTOM + 'overrides.cfg', 'manual edit')
        with self.assertRaisesRegex(ValueError, 'changed'):
            self.store.rollback('boot2')
        self.assertEqual(file.read_text(), 'manual edit')
        self.assertEqual(self.store.load()[1], 'stock-probe')

    def test_corrupt_backup_and_unsafe_paths(self):
        self.stage()
        (self.store.pending / 'files.json').write_text('{}')
        with self.assertRaisesRegex(ValueError, 'checksum'):
            self.store.apply()
        for name in ('../anything', plan.CUSTOM + '../target', '/etc/passwd'):
            with self.assertRaises(ValueError):
                self.store.path(name)
        self.assertEqual(self.plan.text(plan.PRINTER), PRINTER)

    def test_ambiguous_rom_and_unknown_edits_fail_before_writes(self):
        other = self.put('rom/usr/share/klipper/config/F008_other/printer.cfg', TEMPLATE)
        with self.assertRaisesRegex(ValueError, 'unique'):
            self.plan.build()
        other.unlink()
        (self.root / plan.CUSTOM / 'start_print.cfg').unlink()
        self.put(plan.CUSTOM + 'start_print.cfg', 'manual')
        with self.assertRaisesRegex(ValueError, 'START_PRINT'):
            self.plan.build()
        for bad in (PRINTER.replace('position_min: -3', 'position_min: -9'),
                    PROBE + PRINTER,
                    PRINTER.replace('SAVE_CONFIG', 'unknown')):
            with self.assertRaises(ValueError):
                plan.printer_config(bad, TEMPLATE)
        self.assertFalse(self.store.pending.exists())

    def test_conversion_requires_matching_permanent_boot_and_supported_build(self):
        for info in (('B', 'B', app.kernel.CUSTOM), ('A', 'B', INFO[2]), ('B', 'B', 'unknown'),
                     ('A', 'A', app.kernel.STOCK_182), ('B', 'A', app.kernel.DUAL)):
            with patch.object(app.kernel, 'state', return_value=info), self.assertRaises(ValueError):
                app.conversion_kernel(VERSION)
        for version, stock in app.kernel.STOCK_NOTES.items():
            for slot in ('A', 'B'):
                for build, release in ((stock, version), (app.kernel.DUAL, None)):
                    info = (slot, slot, build)
                    with patch.object(app.kernel, 'state', return_value=info), \
                            patch.object(app.kernel, 'check_layout'), \
                            patch.object(app.kernel, 'boot_info', return_value=('hash', (release, build))) as boot:
                        self.assertEqual(app.conversion_kernel(version), info)
                        if build == app.kernel.DUAL:
                            with self.assertRaisesRegex(ValueError, 'first Cartographer'):
                                app.conversion_kernel(version, first_install=True)
                        else:
                            self.assertEqual(app.conversion_kernel(version, first_install=True), info)
                        boot.return_value = ('hash', (version, 'wrong'))
                        with self.assertRaisesRegex(ValueError, 'image mismatch'):
                            app.conversion_kernel(version)

    def test_cancel_and_changed_guard_do_not_stage(self):
        with patch.object(app.kernel, 'digest', return_value=app.kernel.STOCK_PAIRS[VERSION][1]), \
                patch.object(app.kernel, 'guard', side_effect=['before', 'before', 'changed']), \
                patch('builtins.input', side_effect=['', 'RETURN PR TOUCH']):
            app.prepare(self.root, self.store, INFO, VERSION, 'boot1')
            with self.assertRaisesRegex(ValueError, 'Setup changed'):
                app.prepare(self.root, self.store, INFO, VERSION, 'boot1')
        self.assertFalse(self.store.pending.exists())
        self.assertEqual(self.plan.text(plan.PRINTER), PRINTER)

    def test_pending_ota_or_unverified_baseline_blocks_staging(self):
        file = self.put(store.STATE + '/updater/settings-restart-pending', 'pending')
        with self.assertRaisesRegex(ValueError, 'previous update'):
            app.prepare(self.root, self.store, INFO, VERSION, 'boot1')
        file.unlink()
        self.put(store.BASELINE, BASELINE.replace('verified', 'captured'))
        with self.assertRaisesRegex(ValueError, 'Review installed setup'):
            app.prepare(self.root, self.store, INFO, VERSION, 'boot1')

    def test_previously_completed_migrations_remain_complete(self):
        result = self.shell("""
            . installer/menus/update.sh
            migration_catalog() {
                echo 'camera-v1|nozzle-usb-cartographer|is_nozzle_usb_cartographer|existing'
                echo 'core-v2|macros|is_macros|existing'
            }
            printf '%s\\n' camera-v1 core-v2 > "$MIGRATION_COMPLETED"
            migration_pending_entries
        """)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, '')

    def test_pending_requires_new_boot_and_current_probe(self):
        self.stage()
        self.store.apply()
        with self.assertRaisesRegex(ValueError, 'power cycle'):
            app.check_pending(self.store, VERSION, 'boot1', INFO, 'stock-probe')
        status = dict(configfile=dict(config={'prtouch_v3': {}}), probe=dict(z_offset=0),
                      k2_prtouch_safe_xy=dict(conversion_guard=True),
                      bed_mesh=dict(profile_name='', mesh_matrix=[[]], profiles={}),
                      gcode_move=dict(homing_origin=[0, 0, 0, 0]))
        with patch.object(app.kernel, 'guard') as guard, patch.object(app, 'query', return_value={'status': status}):
            app.check_pending(self.store, VERSION, 'boot2', INFO, 'stock-probe')
            guard.assert_called_once_with(INFO, None)
            for section, key, value in (('probe', 'z_offset', 0.1), ('bed_mesh', 'profiles', {'default': 1}),
                                        ('bed_mesh', 'mesh_matrix', [[0]]), ('k2_prtouch_safe_xy', 'conversion_guard', False),
                                        ('configfile', 'config', {'prtouch_v3': {}, 'k2_prtouch_version_compat': {}})):
                with patch.dict(status[section], {key: value}), self.assertRaises(ValueError):
                    app.check_runtime(status)

    def shell(self, code, user_input=''):
        return subprocess.run(['sh', '-eu', '-c', """
            INSTALLER_DIR=$PWD
            MIGRATION_STATE_DIR=$TEST_ROOT/mnt/UDISK/root/.k2-improvements/installer-state/updater
            PRINTER_CFG_DIR=$TEST_ROOT/mnt/UDISK/printer_data/config
            . installer/menus/ota_review.sh
            . installer/menus/workflows.sh
            ui_heading() { :; }
            warn() { echo "$*"; }
            read_prompt() { read -r "$1"; }
            """ + code], input=user_input, text=True, cwd=plan.REPO, capture_output=True,
            env=dict(os.environ, TEST_ROOT=str(self.root), PYTHONDONTWRITEBYTECODE='1'))

    def test_fresh_install_and_other_models_do_not_convert(self):
        result = self.shell("""
            clear() { :; }
            c_cyan() { :; }
            state_available() { :; }
            ui_menu_item() { :; }
            detect_install_profile() { echo fresh; }
            has_cartographer_configuration() { return 1; }
            run_logged_install() { echo "$1 $2"; }
            menu_install_paths
            K2_PRINTER_MODEL=F012
            if menu_return_to_stock; then exit 2; fi
        """, '1\n0\n')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('stock-probe menu_install_no_carto', result.stdout)
        self.assertIn('requires a K2 Plus', result.stdout)

    def test_pending_verification_failure_never_finishes(self):
        self.stage()
        self.store.apply()
        result = self.shell("""
            probe_conversion() { echo "$*"; }
            ota_setup_installed() { return 1; }
            menu_probe_recovery
        """, '1\n')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('verify stock-probe', result.stdout)
        self.assertNotIn('finish stock-probe', result.stdout)

    def test_only_verified_return_retires_old_cartographer_migration_choices(self):
        entries = 'cartographer\ncartographer-plate-workflow\nglobal-touch-offsets\nmaterial-z-offsets\n3do-camera\n'
        previous = self.put(store.STATE + '/updater/installed-before-update', entries)
        self.stage()
        self.store.apply()
        self.assertEqual(previous.read_text(), entries)
        self.store.rollback('boot2')
        self.store.archive()
        self.assertEqual(previous.read_text(), entries)
        self.stage()
        self.store.apply()
        self.store.archive()
        self.assertEqual(previous.read_text(), 'material-z-offsets\n3do-camera\n')

    def test_new_stock_baseline_rotates_stale_backup_filters_carto_extras(self):
        self.stage()
        self.store.apply()
        archive = self.root / store.STATE / 'updater/settings-stock-probe.zip'
        archive.write_bytes(b'old')
        result = self.shell("""
            ota_detect_options() { printf '%s\\n' cartographer-plate-workflow global-touch-offsets material-z-offsets; }
            PROBE_CONVERSION=1 ota_write_snapshot 1.1.8.0 stock-probe "$(ota_setup_options stock-probe)" verified
        """)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(archive.with_suffix('.previous.zip').read_bytes(), b'old')
        with zipfile.ZipFile(archive) as saved:
            self.assertNotIn('cartographer.cfg', saved.namelist())
            self.assertIn(b'HYPER_PLA: 0\n', saved.read('overrides.cfg'))
            self.assertEqual(saved.read('verified-setup').split(b'option=')[1:], [b'material-z-offsets\n'])
