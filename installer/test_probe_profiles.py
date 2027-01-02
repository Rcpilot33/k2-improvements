"""Rehearse complete profile switches with synthetic stock firmware."""
import hashlib
import io
import json
import subprocess
import sys
import unittest
from unittest.mock import patch
import zipfile

import probe_profiles as profiles
import stock_probe as app
import stock_probe_plan as p
import stock_probe_store as storage
import test_stock_probe as fixtures


class ProfileTests(unittest.TestCase):
    def test_conversion_has_no_kernel_management_dependencies(self):
        check = """
import sys
sys.path.insert(0, 'installer')
import stock_probe
assert not {'kernel_slots', 'kernel_install', 'kernel_sync', 'kernel_recovery'} & sys.modules.keys()
"""
        subprocess.run([sys.executable, '-IBS', '-c', check], cwd=p.REPO, check=True)

    setUp = fixtures.Conversion.setUp
    put = fixtures.Conversion.put
    link = fixtures.Conversion.link
    shell = fixtures.Conversion.shell

    def switch(self, source, answer, backup=False):
        with patch.object(app.kernel, 'guard', return_value='idle'), \
                patch.object(app.kernel, 'digest', return_value=app.kernel.STOCK_PAIRS[fixtures.VERSION][1]), \
                patch('builtins.input', return_value=answer):
            app.prepare(self.root, self.store, fixtures.INFO, fixtures.VERSION, 'first', source, backup)

    def finish(self, setup):
        record, phase = self.store.load()
        self.assertEqual(phase.split()[0], setup)
        self.store.check(record['changes'], 1)
        self.put(storage.BASELINE, fixtures.BASELINE.replace('setup=cartographer', 'setup=' + setup))
        self.store.archive()

    def to_stock(self):
        self.switch(profiles.CARTO, 'RETURN PR TOUCH')
        self.finish(profiles.STOCK)

    def test_homed_conversion_with_residual_heat_rechecks_heaters_and_keeps_recovery_strict(self):
        k = app.kernel
        status = dict(webhooks=dict(state='ready'), motor_control=dict(motor_ready=True),
                      print_stats=dict(state='complete'), pause_resume=dict(is_paused=False),
                      virtual_sdcard=dict(is_active=False), idle_timeout=dict(state='Ready'),
                      toolhead=dict(homed_axes='xyz'), k2_nozzle_video=dict(running=False))
        status['mcu cartographer'] = dict(mcu_version='CARTOGRAPHER v4 6.2.0')
        status['extruder'] = dict(power=0, target=0, temperature=43.85)
        status['heater_bed'] = dict(power=0, target=0, temperature=54.05)
        status['heater_generic chamber_heater'] = dict(power=0, target=0, temperature=55)

        def response(url, timeout):
            result = {'objects': list(status)} if url.endswith('/list') else {'status': status}
            return io.BytesIO(json.dumps({'result': result}).encode())

        def reheat(prompt):
            status['heater_bed']['target'] = 60
            return 'RETURN PR TOUCH'

        with patch.multiple(k, PROBE=self.root / 'probe', LINK=self.root / 'link'), \
                patch.object(k, 'check_layout'), patch.object(k, 'state', return_value=fixtures.INFO), \
                patch.object(k, 'urlopen', side_effect=response), patch.object(k, 'probe'), \
                patch.object(k, 'pair', return_value='unchanged'), patch.object(k, 'inspect_pair'), \
                patch.object(k, 'digest', return_value=k.STOCK_PAIRS[fixtures.VERSION][1]):
            with patch('builtins.input', side_effect=reheat), self.assertRaisesRegex(RuntimeError, 'Heaters'):
                app.prepare(self.root, self.store, fixtures.INFO, fixtures.VERSION, 'first')
            self.assertFalse(self.store.pending.exists())
            self.assertEqual(self.plan.text(p.PRINTER), fixtures.PRINTER)
            status['heater_bed']['target'] = 0
            with patch('builtins.input', return_value='RETURN PR TOUCH'):
                app.prepare(self.root, self.store, fixtures.INFO, fixtures.VERSION, 'first')
            del status['mcu cartographer']
            with self.assertRaisesRegex(RuntimeError, 'unhomed'):
                app.check_pending(self.store, fixtures.VERSION, 'second', fixtures.INFO, profiles.STOCK)
            with patch.object(app, 'query', side_effect=[{'state': 'ready'}, {'status': status}]), \
                    self.assertRaisesRegex(RuntimeError, 'unhomed'):
                app.check_recovery_idle()
            status['toolhead']['homed_axes'] = ''
            with self.assertRaisesRegex(RuntimeError, 'Bed must be below 50'):
                app.check_pending(self.store, fixtures.VERSION, 'second', fixtures.INFO, profiles.STOCK)
            with patch.object(app, 'query', side_effect=[{'state': 'ready'}, {'status': status}]), \
                    self.assertRaisesRegex(RuntimeError, 'Bed must be below 50'):
                app.check_recovery_idle()
            self.finish(profiles.STOCK)
            status['toolhead']['homed_axes'] = 'xy'
            app.prepare(self.root, self.store, fixtures.INFO, fixtures.VERSION, 'second', profiles.STOCK,
                        backup_only=True)
            self.assertFalse(self.store.pending.exists())
            with patch('builtins.input', return_value='RESTORE CARTOGRAPHER'):
                app.prepare(self.root, self.store, fixtures.INFO, fixtures.VERSION, 'second', profiles.STOCK)
            self.finish(profiles.CARTO)

    def test_filamentdeck_already_present_survives_reinstall_restore_and_rollback(self):
        fd = '[include filament-manager-api.cfg]\n'
        fluidd = '[include updates/fluidd.cfg]\n'
        carto = '[include updates/cartographer.cfg]\n'
        moon = self.put(p.MOONRAKER, '[server]\n' + fd + carto + fluidd)
        api = self.put(p.CFG + 'filament-manager-api.cfg', '[filament_manager]\n')
        self.to_stock()
        self.assertEqual(moon.read_text(), '[server]\n' + fd + fluidd)
        path = profiles.path_for(self.root, profiles.CARTO)
        archive = path.read_bytes()
        current = ('[server]\n# keep these settings\n' + fluidd + '\n' + fd).encode()
        moon.write_bytes(current)
        moon.chmod(0o600)
        with patch('builtins.print') as log:
            profiles.describe_moonraker(p.snapshot(moon), p.regular(('[server]\n' + fd + fluidd).encode()))
        log.assert_any_call('  FilamentDeck include after original conversion: present')
        log.assert_any_call('  FilamentDeck include now: present')
        self.assertNotIn('keep these settings', str(log.call_args_list))
        self.switch(profiles.STOCK, 'RESTORE CARTOGRAPHER')
        self.assertEqual(p.snapshot(moon), p.regular(current + carto.encode(), 0o600))
        self.assertEqual(path.read_bytes(), archive)
        self.store.rollback('second')
        self.assertEqual(p.snapshot(moon), p.regular(current, 0o600))
        self.store.archive()
        self.switch(profiles.STOCK, 'RESTORE CARTOGRAPHER')
        self.finish(profiles.CARTO)
        self.switch(profiles.CARTO, 'RESTORE PR TOUCH')
        self.finish(profiles.STOCK)
        self.assertEqual(p.snapshot(moon), p.regular(current, 0o600))
        self.assertEqual(api.read_text(), '[filament_manager]\n')

    def test_legacy_profile_preserves_new_includes_file_mode_and_line_endings(self):
        self.to_stock()
        moon = self.root / p.MOONRAKER
        current = b'[server]\r\n[include *.cfg]\r\n[include filament-manager-api.cfg]'
        moon.write_bytes(current)
        moon.chmod(0o640)
        self.switch(profiles.STOCK, 'RESTORE CARTOGRAPHER')
        self.assertEqual(p.snapshot(moon), p.regular(current + b'\r\n[include updates/cartographer.cfg]\r\n', 0o640))
        self.store.rollback('second')
        self.assertEqual(p.snapshot(moon), p.regular(current, 0o640))

    def test_moonraker_conflicts_and_unmanaged_updater_stop_before_backup(self):
        self.to_stock()
        moon = self.root / p.MOONRAKER
        for conflict in ('[include updates/cartographer.cfg]', '[update_manager Cartographer]',
                         '[include updates/*.cfg]', '[include ./updates/carto*.cfg]'):
            current = '[server]\n' + conflict + '\n'
            moon.write_text(current)
            with self.assertRaisesRegex(ValueError, 'Conflicting Cartographer'):
                self.switch(profiles.STOCK, 'RESTORE CARTOGRAPHER')
            self.assertEqual(moon.read_text(), current)
        moon.write_text('[server]\n[include filament-manager-api.cfg]\n')
        self.put(p.CFG + p.CARTO_UPDATER, '[update_manager user]\n')
        with self.assertRaisesRegex(ValueError, 'Managed file changed'):
            self.switch(profiles.STOCK, 'RESTORE CARTOGRAPHER')
        self.assertFalse(self.store.pending.exists())
        self.assertFalse(profiles.path_for(self.root, profiles.STOCK).exists())

    def test_invalid_saved_moonraker_delta_and_nonregular_live_config_refused(self):
        stock = p.regular(b'[server]\n')
        carto = p.regular(b'[server]\n[include updates/cartographer.cfg]\n')
        for value in (None, {'link': '/tmp/other'}):
            with self.assertRaisesRegex(ValueError, 'Missing or linked'):
                profiles.restore_moonraker(value, carto, stock)
        for extra in (b'[include updates/cartographer.cfg]\n', b'[include unrelated.cfg]\n'):
            with self.assertRaises(ValueError):
                profiles.restore_moonraker(stock, p.regular(profiles.raw(carto) + extra), stock)

    def test_cross_kernel_restore_and_return_preserve_launcher_and_backups(self):
        self.to_stock()
        k = app.kernel
        cfg = p.CUSTOM + 'cartographer.cfg'
        saved = profiles.load(self.root, profiles.CARTO, fixtures.VERSION, 'printer')
        fingerprint = hashlib.sha256(profiles.raw(saved['files'][cfg])).hexdigest()
        for slot in ('B', 'A'):
            info = (slot, slot, k.DUAL)
            route = k.DUAL_ROUTES[slot]
            data = k.render_launcher(slot, k.DUAL, '1' * 64, fingerprint)
            path = self.root / route.relative_to('/')
            path.write_bytes(data)
            path.chmod(0o755)
            with patch.object(k, 'check_pr_touch'), patch.object(k.launcher, 'identify'), \
                    patch.object(k, 'guard', return_value='idle') as guard, \
                    patch.object(k, 'digest', side_effect=lambda file: k.STOCK_PAIRS[fixtures.VERSION][1]
                                 if str(file).startswith('/dev/') else hashlib.sha256(file.read_bytes()).hexdigest()), \
                    patch('builtins.input', side_effect=['RESTORE CARTOGRAPHER', 'RESTORE PR TOUCH']):
                app.prepare(self.root, self.store, info, fixtures.VERSION, 'first', profiles.STOCK)
                guard.assert_called_with(info, None, allow_homed=True, allow_warm_bed_chamber=True)
                self.assertEqual(p.snapshot(self.root / p.PROBE_LINK), dict(link=str(route)))
                with self.assertRaisesRegex(ValueError, 'kernel changed'):
                    app.check_pending(self.store, fixtures.VERSION, 'second', (slot, slot, k.STOCK), profiles.CARTO)
                app.check_pending(self.store, fixtures.VERSION, 'second', info, profiles.CARTO)
                guard.assert_called_with(info, route)
                self.finish(profiles.CARTO)
                app.prepare(self.root, self.store, info, fixtures.VERSION, 'second', profiles.CARTO)
                guard.assert_called_with(info, route, allow_homed=True, allow_warm_bed_chamber=True)
                self.assertIsNone(p.snapshot(self.root / p.PROBE_LINK))
                self.assertEqual(path.read_bytes(), data)
                self.finish(profiles.STOCK)
        self.switch(profiles.STOCK, 'RESTORE CARTOGRAPHER')
        self.assertEqual(p.snapshot(self.root / p.PROBE_LINK), dict(link=str(k.BRIDGE)))
        self.store.rollback('third')
        self.assertIsNone(p.snapshot(self.root / p.PROBE_LINK))

    def test_missing_wrong_and_modified_native_launchers_refused_before_staging(self):
        self.to_stock()
        k = app.kernel
        info = ('B', 'B', k.DUAL)
        saved = profiles.load(self.root, profiles.CARTO, fixtures.VERSION, 'printer')
        path = self.root / k.DUAL_ROUTES['B'].relative_to('/')
        with self.assertRaisesRegex(ValueError, 'Missing native'):
            app.check_restore_route(self.root, info, saved)
        cfg = hashlib.sha256(profiles.raw(saved['files'][p.CUSTOM + 'cartographer.cfg'])).hexdigest()
        for data in (k.render_launcher('A', k.DUAL, '1' * 64, cfg),
                     k.render_launcher('B', k.DUAL, '1' * 64, '2' * 64),
                     k.render_launcher('B', k.DUAL, '1' * 64, cfg) + b'# edit'):
            path.write_bytes(data)
            path.chmod(0o755)
            with self.assertRaisesRegex(ValueError, 'does not match'):
                app.check_restore_route(self.root, info, saved)
        saved['changes'][p.PROBE_LINK][0] = dict(link='/tmp/unmanaged')
        with self.assertRaisesRegex(ValueError, 'Unrecognized saved'):
            app.check_restore_route(self.root, fixtures.INFO, saved)
        self.assertFalse(self.store.pending.exists())

    def test_round_trip_full_save_config_material_offsets_and_shared_settings(self):
        self.put(profiles.KAMP, 'carto purge')
        self.put(profiles.SLICERS, '{"slicers":"orca"}')
        original = {name: p.snapshot(self.root / name) for name in profiles.SETTINGS}
        self.to_stock()
        with zipfile.ZipFile(profiles.path_for(self.root, profiles.CARTO)) as z:
            self.assertEqual(z.read('printer.cfg'), fixtures.PRINTER.encode())
            self.assertTrue(z.read('SAVE_CONFIG.cfg').endswith(b'pid_kp = 23\n'))
            self.assertIn(b'cartographer touch_model default', z.read('SAVE_CONFIG.cfg'))
        self.put(profiles.KAMP, 'stock purge')
        self.put(profiles.OVERRIDES, self.plan.text(profiles.OVERRIDES).replace('111', '109'))
        stock = self.plan.text(p.PRINTER) + '#*# [bed_mesh Stock]\n#*# points = 4,5\n'
        self.put(p.PRINTER, stock)
        self.switch(profiles.STOCK, 'RESTORE CARTOGRAPHER')
        self.finish(profiles.CARTO)
        self.assertEqual(original, {name: p.snapshot(self.root / name) for name in profiles.SETTINGS})
        self.switch(profiles.CARTO, 'RESTORE PR TOUCH')
        self.finish(profiles.STOCK)
        self.assertEqual(self.plan.text(p.PRINTER), stock)
        self.assertEqual(self.plan.text(profiles.KAMP), 'stock purge')
        self.assertIn('109', self.plan.text(profiles.OVERRIDES))

    def test_cancel_and_incompatible_profile_never_change_printer(self):
        self.to_stock()
        before = self.plan.text(p.PRINTER)
        self.switch(profiles.STOCK, '')
        self.assertFalse(profiles.path_for(self.root, profiles.STOCK).exists())
        for firmware, printer in (('1.1.8.2', 'printer'), (fixtures.VERSION, 'different')):
            with self.assertRaisesRegex(ValueError, 'another printer'):
                profiles.load(self.root, profiles.CARTO, firmware, printer)
        profiles.path_for(self.root, profiles.CARTO).write_bytes(b'broken')
        with self.assertRaises(zipfile.BadZipFile):
            self.switch(profiles.STOCK, 'RESTORE CARTOGRAPHER')
        self.assertFalse(self.store.pending.exists())
        self.assertEqual(before, self.plan.text(p.PRINTER))

    def test_first_conversion_saves_verified_stock_without_a_carto_profile(self):
        self.to_stock()
        profiles.path_for(self.root, profiles.CARTO).unlink()
        name = p.CUSTOM + 'plate_aware_mesh.cfg'
        self.link(name, profiles.STOCK_LINKS[name] + 'plate_aware_mesh.cfg')
        self.put(profiles.MAIN, self.plan.text(profiles.MAIN) + '[include plate_aware_mesh.cfg]\n')
        self.put(p.PRINTER, self.plan.text(p.PRINTER) + '#*# [bed_mesh stock]\n#*# points = 4,5\n')
        self.switch(profiles.STOCK, '', backup=True)
        self.assertFalse(self.store.pending.exists())
        profile = profiles.load(self.root, profiles.STOCK, fixtures.VERSION, 'printer')
        self.assertEqual(profile['files'][p.PRINTER], p.snapshot(self.root / p.PRINTER))
        self.put(profiles.MAIN, fixtures.MAIN + '[include plate_aware_mesh.cfg]\n')
        self.put(p.PRINTER, self.plan.text(p.PRINTER).replace(fixtures.PROBE, ''))
        for _ in range(2):
            profiles.finish_first_install(self.root, profile)
        self.assertIsNone(p.snapshot(self.root / name))
        self.assertNotIn('plate_aware_mesh', self.plan.text(profiles.MAIN))
        self.assertNotIn('[bed_mesh stock]', self.plan.text(p.PRINTER))
        self.assertIn('[input_shaper]', self.plan.text(p.PRINTER))
        self.assertEqual(profiles.load(self.root, profiles.STOCK, fixtures.VERSION, 'printer'), profile)

    def test_first_install_resets_custom_materials_only_in_start_print(self):
        extra = '[gcode_macro unrelated]\nvariable_offset_HYPER_PLA: 0.2\n'
        self.put(profiles.OVERRIDES, fixtures.OVERRIDES + extra)
        subprocess.run([sys.executable, '-B', p.REPO / 'features/macros/overrides/reset_probe_offsets.py',
                        self.root / profiles.OVERRIDES], check=True)
        text = self.plan.text(profiles.OVERRIDES)
        self.assertIn('variable_offset_PETG_HS: 0 # custom', text)
        self.assertIn('variable_offset_HYPER_PLA: 0\n', text)
        self.assertIn('variable_bed_assist_bed_target: 111', text)
        self.assertTrue(text.endswith(extra))

    def test_saved_native_offset_restores_commented_factory_line(self):
        self.to_stock()
        stock = self.plan.text(p.PRINTER).replace('z_offset:', '#z_offset:')
        self.put(p.PRINTER, stock)
        with self.assertRaisesRegex(ValueError, 'hardware settings changed'):
            self.switch(profiles.STOCK, 'RESTORE CARTOGRAPHER')
        stock += '#*# [prtouch_v3]\n#*# z_offset = 0.012\n'
        self.put(p.PRINTER, stock)
        self.switch(profiles.STOCK, 'RESTORE CARTOGRAPHER')
        self.finish(profiles.CARTO)
        self.switch(profiles.CARTO, 'RESTORE PR TOUCH')
        self.assertEqual(self.plan.text(p.PRINTER), stock)

    def test_verified_previous_start_updates_only_the_managed_body(self):
        name = p.SAFE + 'start_print.cfg'
        key = p.CUSTOM + 'start_print.cfg'
        original = b'old managed macro\n'
        digest = hashlib.sha256(original).hexdigest()
        wrapper = (b'  # === BEGIN surface-selection wrapper ===\n'
                   b'  CARTOGRAPHER_SCAN_MODEL LOAD={SURFACE}\n'
                   b'  # === END surface-selection wrapper ===\n\n')
        changes = {key: [p.regular(wrapper + original), None]}
        profile = dict(changes=changes, sources={name: digest})
        with patch.object(profiles, 'PRE_ADAPTIVE_START', digest):
            current = profiles.raw(profiles.checked_start_print(profile))
            self.assertEqual(current.count(wrapper), 1)
            self.assertEqual(current.replace(wrapper, b''), (p.REPO / name).read_bytes())
            with patch.object(profiles, 'ADAPTIVE_START', digest), \
                    patch.object(profiles, 'PRE_ADAPTIVE_START', 'unrelated'):
                self.assertEqual(profiles.raw(profiles.checked_start_print(profile)), current)
            changes[key][0] = p.regular(wrapper + original + b'custom change\n')
            with self.assertRaisesRegex(ValueError, 'Review the saved START_PRINT'):
                profiles.checked_start_print(profile)
            profile['sources']['camera'] = 'changed'
            with self.assertRaisesRegex(ValueError, 'Installer files changed'):
                profiles.checked_start_print(profile)

    def test_changed_installer_sources_stop_before_overwriting_the_printer(self):
        self.to_stock()
        with patch.object(profiles, 'copied_sources', return_value={'start_print.cfg': 'different'}):
            with self.assertRaisesRegex(ValueError, 'Installer files changed'):
                self.switch(profiles.STOCK, 'RESTORE CARTOGRAPHER')
        self.assertFalse(self.store.pending.exists())

    def test_rollback_to_stock_after_wrong_scanner_and_interruption(self):
        self.to_stock()
        stock = self.plan.text(p.PRINTER)
        self.switch(profiles.STOCK, 'RESTORE CARTOGRAPHER')
        self.put('sys/bus/usb/devices/1-2/serial', 'other-scanner')
        with patch.object(app.kernel, 'guard'), self.assertRaisesRegex(ValueError, 'scanner differs'):
            app.check_pending(self.store, fixtures.VERSION, 'second', fixtures.INFO, profiles.CARTO)
        self.store.phase('restoring')
        self.store.rollback('second')
        self.assertEqual(self.store.load()[1], 'stock-probe second')
        self.assertEqual(self.plan.text(p.PRINTER), stock)
        with self.assertRaisesRegex(ValueError, 'power cycle'):
            app.check_pending(self.store, fixtures.VERSION, 'second', fixtures.INFO, profiles.STOCK)

    def test_legacy_carto_profile_round_trip_preserves_stock_mesh_mode(self):
        self.to_stock()
        old = profiles.load(self.root, profiles.CARTO, fixtures.VERSION, 'printer')
        names = (profiles.MESH_CONFIG, profiles.MESH_HELPER, profiles.MESH_MODE)
        for name in names:
            old['files'].pop(name)
        profiles.save(self.root, old)
        original = profiles.path_for(self.root, profiles.CARTO).read_bytes()
        for name in names[:2]:
            self.link(name, profiles.STOCK_LINKS[name] + name.split('/')[-1])
        self.put(profiles.MAIN, self.plan.text(profiles.MAIN) + '[include prtouch_adaptive_mesh.cfg]\n')
        self.put(profiles.MESH_MODE, '{"mode":"SAVED"}')
        before = {name: p.snapshot(self.root / name) for name in names}
        self.switch(profiles.STOCK, 'RESTORE CARTOGRAPHER')
        self.finish(profiles.CARTO)
        self.assertEqual(profiles.path_for(self.root, profiles.CARTO).read_bytes(), original)
        for name in names:
            self.assertIsNone(p.snapshot(self.root / name))
        self.assertNotIn('prtouch_adaptive_mesh.cfg', self.plan.text(profiles.MAIN))
        self.switch(profiles.CARTO, 'RESTORE PR TOUCH')
        self.finish(profiles.STOCK)
        self.assertEqual(before, {name: p.snapshot(self.root / name) for name in names})
        self.assertEqual(self.plan.text(profiles.MAIN).count('[include prtouch_adaptive_mesh.cfg]'), 1)

    def test_stock_extras_do_not_carry_to_cartographer(self):
        self.to_stock()
        name = p.CUSTOM + 'plate_aware_mesh.cfg'
        self.link(name, profiles.STOCK_LINKS[name] + 'plate_aware_mesh.cfg')
        self.put(profiles.MAIN, self.plan.text(profiles.MAIN) + '[include plate_aware_mesh.cfg]\n')
        self.put(profiles.SLICERS, '{"slicers":"both"}')
        self.switch(profiles.STOCK, 'RESTORE CARTOGRAPHER')
        self.finish(profiles.CARTO)
        self.assertIsNone(p.snapshot(self.root / name))
        self.assertNotIn('plate_aware_mesh.cfg', self.plan.text(profiles.MAIN))
        self.switch(profiles.CARTO, 'RESTORE PR TOUCH')
        self.assertTrue((self.root / name).is_symlink())
        self.assertIn('[include plate_aware_mesh.cfg]', self.plan.text(profiles.MAIN))
        self.assertEqual(self.plan.text(profiles.SLICERS), '{"slicers":"both"}')

    def test_repeat_save_keeps_previous_and_rejects_changed_hardware(self):
        self.to_stock()
        self.switch(profiles.STOCK, '', backup=True)
        path = profiles.path_for(self.root, profiles.STOCK)
        first = path.read_bytes()
        self.put(profiles.KAMP, 'updated')
        self.switch(profiles.STOCK, '', backup=True)
        self.switch(profiles.STOCK, '', backup=True)
        self.assertEqual(path.with_suffix('.previous.zip').read_bytes(), first)
        self.put(p.PRINTER, self.plan.text(p.PRINTER).replace('position_min: -3', 'position_min: -4'))
        with self.assertRaisesRegex(ValueError, 'hardware settings changed'):
            self.switch(profiles.STOCK, 'RESTORE CARTOGRAPHER')
        self.assertFalse(self.store.pending.exists())

    def test_menu_sends_verified_stock_to_profile_when_present(self):
        self.to_stock()
        result = self.shell("""
            K2_PRINTER_MODEL=F008
            clear() { :; }
            c_cyan() { :; }
            state_available() { :; }
            state_installed() { :; }
            ui_menu_item() { echo "$2"; }
            detect_install_profile() { echo 'stock probe / no-Cartographer'; }
            has_cartographer_configuration() { return 1; }
            run_logged_install() { echo "$*"; }
            press_enter() { :; }
            menu_install_paths
        """, '2\n0\n')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('Restore saved Cartographer setup', result.stdout)
        self.assertIn('probe_conversion restore-carto', result.stdout)
        self.assertNotIn('menu_install_all', result.stdout)

    def test_stock_conversion_requires_backup_before_install_but_fresh_setup_does_not(self):
        script = """
            . installer/menus/install_all.sh
            firmware_advisory() { :; }
            _INSTALL_ALL_ORDER='first|false|missing'
            K2_PRINTER_MODEL=F008
            clear() { :; }
            c_yellow() { :; }
            state_pending() { :; }
            confirm() { return 0; }
            migration_require_idle() { :; }
            has_cartographer_configuration() { return 1; }
            detect_installed_firmware() { echo 1.1.8.0; }
            detect_install_profile() { echo "$profile"; }
            probe_conversion() { echo "$1"; return 1; }
            bootstrap_needs_review=1
            ota_repair_bootstrap() { echo 'start install'; return 1; }
            menu_install_all
        """
        for name, baseline, message in (
                ('fresh', '', 'start install'),
                ('stock probe / no-Cartographer', '', 'Review the installed stock setup'),
                ('stock probe / no-Cartographer', 'setup=stock-probe', 'Stock profile backup failed')):
            self.put(storage.BASELINE, baseline)
            result = self.shell("profile='%s'\n" % name + script)
            self.assertIn(message, result.stdout, result.stderr)
            self.assertEqual('save-stock' in result.stdout, bool(baseline))
            self.assertEqual('start install' in result.stdout, name == 'fresh')

    def test_only_matching_stock_mesh_and_native_offset_accepted(self):
        self.to_stock()
        config = self.plan.text(p.PRINTER) + '#*# [bed_mesh Stock]\n#*# points = 4,5\n'
        expected = p.regular(config.encode())
        status = dict(configfile=dict(config={'prtouch_v3': {'z_offset': '0'}}), probe=dict(z_offset=0),
                      k2_prtouch_safe_xy=dict(conversion_guard=True),
                      bed_mesh=dict(profile_name='', mesh_matrix=[[]], profiles={'Stock': {}}),
                      gcode_move=dict(homing_origin=[0, 0, 0, 0]))
        app.check_runtime(status, expected)
        with self.assertRaises(ValueError):
            app.check_runtime(status)
        status['bed_mesh']['profiles'] = {'unrelated': {}}
        with self.assertRaises(ValueError):
            app.check_runtime(status, expected)
