"""Exercise firmware selection without USB access or importing the flasher."""
import ast
import hashlib
from pathlib import Path
import pathlib
import re
import struct
from typing import Optional
import unittest
from unittest.mock import MagicMock, patch


ROOT = Path(__file__).resolve().parent


class FirmwareSelectionTests(unittest.TestCase):
    def setUp(self):
        tree = ast.parse((ROOT / 'flash.py').read_text(encoding='utf-8'))
        nodes = [n for n in tree.body if
                 isinstance(n, ast.FunctionDef) and n.name in
                 ('prompt_firmware', 'scan_flash_for_version', '_print_unsupported_device',
                  'v4_plugin_supported', 'plugin_support_error', 'format_firmware_label', 'read_630_variant')
                 or isinstance(n, ast.Assign) and any(
                     isinstance(t, ast.Name) and t.id in ('V3_610_CHECKSUMS', 'V4_PLUGIN_CHECKSUMS',
                                                        'LEGACY_CHECKSUMS', 'BUNDLED_CHECKSUMS', 'MANAGED_PLUGIN_DIR', 'AUDITED_CONSTANTS_SHA256')
                     for t in n.targets)]
        self.env = dict(pathlib=pathlib, Optional=Optional, hashlib=hashlib, re=re,
                        struct=struct, FlashError=RuntimeError, __file__=str(ROOT / 'flash.py'))
        for name in ('console', 'Text', 'Panel', 'Table', 'box', 'Prompt'):
            self.env[name] = MagicMock()
        exec(compile(ast.Module(body=nodes, type_ignores=[]), 'flash.py', 'exec'), self.env)

    def choose(self, choice, mcu='stm32f042x6'):
        self.env['Prompt'].ask.return_value = choice
        return self.env['prompt_firmware'](mcu, 'USB', '5.1.0')

    def test_new_v3_defaults_and_legacy_choices(self):
        self.assertEqual(self.choose('').name,
                         'CartographerV3_6.1.0_USB_full_8kib_offset.bin')
        self.assertEqual(self.choose('2').name,
                         'CartographerV3_6.1.0_USB_lite_8kib_offset.bin')
        self.assertEqual(self.choose('3'), 'ABORT')
        self.assertEqual(self.choose('4').name, 'Survey_Cartographer_USB_8kib_offset.bin')
        self.assertEqual(self.choose('5').name,
                         'Survey_Cartographer_K1_USB_8kib_offset.bin')

        rows = [call.args for call in
                self.env['Table'].return_value.add_row.call_args_list[-5:]]
        self.assertEqual(rows[0][1], 'V3 6.1.0 Full')
        self.assertIn('Recommended', rows[0][2])
        self.assertEqual(rows[1][1], 'V3 6.1.0 Lite')
        self.assertIn('conservative', rows[1][2])
        self.assertEqual(rows[3][1], 'V3 5.1.0 Full')
        self.assertIn('Legacy rollback', rows[3][2])
        self.assertEqual(rows[4][1], 'V3 5.1.0 Lite')
        self.assertIn('Legacy', rows[4][2])

    def test_new_images_and_embedded_hardware_version(self):
        for choice, variant in [('1', 'full'), ('2', 'lite')]:
            path = self.choose(choice)
            self.assertEqual(path.name, f'CartographerV3_6.1.0_USB_{variant}_8kib_offset.bin')
            data = path.read_bytes()
            self.assertEqual(hashlib.sha256(data).hexdigest(), self.env['V3_610_CHECKSUMS'][path.name])
            flasher = MagicMock(block_size=64, app_start_addr=0x08002000)
            def read_block(command, payload, **kwargs):
                offset = struct.unpack('<I', payload)[0] - flasher.app_start_addr
                return payload + data[offset:offset + 64]
            flasher.send_command.side_effect = read_block
            info = self.env['scan_flash_for_version'](flasher, 'stm32f042x6')
            self.assertIn('6.1.0', info['version'])
            self.assertEqual(info['config']['MCU'], 'stm32f042x6')

    def test_corrupt_or_missing_image_refused(self):
        with patch.object(Path, 'read_bytes', return_value=b'corrupted'):
            self.assertIsNone(self.choose('1'))
            for mcu in ('stm32f042x6', 'stm32g431xx'):
                for choice in ('4', '5'):
                    self.assertIsNone(self.choose(choice, mcu))
        with patch.object(Path, 'is_file', return_value=False):
            self.assertIsNone(self.choose('2'))

    def test_v4_and_unsupported_hardware(self):
        self.env['v4_plugin_supported'] = lambda: True
        self.assertEqual(self.choose('1', 'stm32g431xx').name,
                         'CartographerV4_6.2.0_USB_full_8kib_offset.bin')
        self.assertEqual(self.env['Prompt'].ask.call_args.kwargs['choices'], ['', '1', '2', '3', '4', '5'])
        self.assertEqual(self.choose('', 'stm32g431xx').name,
                         'CartographerV4_6.2.0_USB_full_8kib_offset.bin')
        self.assertEqual(self.choose('4', 'stm32g431xx').name,
                         'CartographerV4_6.0.0_USB_full_8kib_offset.bin')
        self.assertEqual(self.choose('5', 'stm32g431xx').name,
                         'CartographerV4_6.0.0_USB_lite_8kib_offset.bin')

        rows = [call.args for call in
                self.env['Table'].return_value.add_row.call_args_list[-5:]]
        self.assertEqual(rows[0][1], 'V4 6.2.0 Full')
        self.assertIn('Recommended', rows[0][2])
        self.assertEqual(rows[1][1], 'V4 6.2.0 Lite')
        self.assertIn('conservative', rows[1][2])
        self.assertEqual(rows[3][1], 'V4 6.0.0 Full')
        self.assertIn('Legacy rollback', rows[3][2])
        self.assertEqual(rows[4][1], 'V4 6.0.0 Lite')
        self.assertIn('Legacy', rows[4][2])
        self.assertEqual(self.choose('3', 'stm32g431xx'), 'ABORT')
        self.assertIsNone(self.choose('4', 'unknown'))

    def test_v4_620_requires_audited_plugin(self):
        with patch.object(Path, 'read_bytes', side_effect=FileNotFoundError):
            self.assertFalse(self.env['v4_plugin_supported']())
        with patch.object(Path, 'read_bytes', return_value=b'old plugin'):
            self.assertFalse(self.env['v4_plugin_supported']())
        self.env['v4_plugin_supported'] = lambda: False
        for choice in ('1', '2', '6', '7'):
            self.assertIsNone(self.choose(choice, 'stm32g431xx'))

    def test_v4_620_images_and_version_detection(self):
        self.env['v4_plugin_supported'] = lambda: True
        for choice, variant in [('1', 'full'), ('2', 'lite')]:
            path = self.choose(choice, 'stm32g431xx')
            self.assertEqual(path.name, f'CartographerV4_6.2.0_USB_{variant}_8kib_offset.bin')
            data = path.read_bytes()
            self.assertEqual(hashlib.sha256(data).hexdigest(), self.env['V4_PLUGIN_CHECKSUMS'][path.name])
            flasher = MagicMock(block_size=64, app_start_addr=0x08002000)
            def read_block(command, payload, **kwargs):
                offset = struct.unpack('<I', payload)[0] - flasher.app_start_addr
                return payload + data[offset:offset + 64]
            flasher.send_command.side_effect = read_block
            info = self.env['scan_flash_for_version'](flasher, 'stm32g431xx')
            self.assertEqual(info['version'], 'CARTOGRAPHER v4 6.2.0' + (' Lite' if variant == 'lite' else ''))
            self.assertEqual(info['config']['MCU'], 'stm32g431xx')
            self.assertEqual(info['config']['CARTOGRAPHER_SENSOR_FREQ_DIVISOR'], 8)
        with patch.object(Path, 'read_bytes', return_value=b'corrupt'):
            self.assertIsNone(self.choose('1', 'stm32g431xx'))
        with patch.object(Path, 'is_file', return_value=False):
            self.assertIsNone(self.choose('2', 'stm32g431xx'))

    def test_optional_v42_images_require_confirmation_and_match_hardware(self):
        self.env['v4_plugin_supported'] = lambda: True
        prompt = self.env['Prompt'].ask
        for key, variant in [('6', 'full'), ('7', 'lite')]:
            prompt.side_effect = [key]
            self.assertIsNone(self.choose(key, 'stm32g431xx'))
            prompt.side_effect = ['V4.2']
            self.assertIsNone(self.choose('V4.2', 'stm32g431xx'))
            prompt.side_effect = [key]
            path = self.env['prompt_firmware']('stm32g431xx', 'USB', v42_confirmed=True)
            self.assertEqual(path.name, f'CartographerV4_6.3.0_USB_{variant}_8kib_offset.bin')
            data = path.read_bytes()
            flasher = MagicMock(block_size=64, app_start_addr=0x08002000)
            def read_block(command, payload, **kwargs):
                offset = struct.unpack('<I', payload)[0] - flasher.app_start_addr
                return payload + data[offset:offset + 64]
            flasher.send_command.side_effect = read_block
            info = self.env['scan_flash_for_version'](flasher, 'stm32g431xx')
            self.assertEqual(info['version'], 'CARTOGRAPHER 6.3.0')
            self.assertEqual(self.env['read_630_variant'](flasher), variant.title())
            flasher.send_command.side_effect = lambda cmd, payload, **kw: payload + bytes(64)
            self.assertIsNone(self.env['read_630_variant'](flasher))
            self.assertEqual(info['config']['MCU'], 'stm32g431xx')
            self.assertIn('i2c1_PA13_PA14', info['enumerations']['i2c_bus'])
            self.assertEqual(info['config']['CARTOGRAPHER_SENSOR_FREQ_DIVISOR'], 8)
        prompt.side_effect = None

    def test_detected_v42_offers_optional_images_and_keeps_default(self):
        self.env['v4_plugin_supported'] = lambda: True
        for choice, version in [('', '6.2.0'), ('6', '6.3.0'), ('7', '6.3.0')]:
            self.env['Prompt'].ask.return_value = choice
            path = self.env['prompt_firmware']('stm32g431xx', 'USB', v42_confirmed=True)
            self.assertIn(version, path.name)
            self.assertNotIn('V4.2', self.env['Prompt'].ask.call_args.kwargs['choices'])
        with patch.object(Path, 'read_bytes', return_value=b'corrupt'):
            self.env['Prompt'].ask.return_value = '6'
            self.assertIsNone(self.env['prompt_firmware']('stm32g431xx', 'USB', v42_confirmed=True))
        self.assertIsNone(self.choose('6', 'stm32f042x6'))

    def test_combined_recovery_contains_matching_application_at_katapult_offset(self):
        recovery = (ROOT / 'dfu/recover.sh').read_text()
        for target in ('V3_6.1.0', 'V4_6.2.0'):
            for variant in ('full', 'lite'):
                build = f'{target}_USB_{variant}'
                combined = ROOT / 'dfu/firmware' / f'{build}_combined.bin'
                data = combined.read_bytes()
                self.assertIn(combined.name, recovery)
                self.assertIn(hashlib.sha256(data).hexdigest(), recovery)
                app = ROOT / 'firmware' / f'Cartographer{build}_8kib_offset.bin'
                self.assertEqual(data[8192:], app.read_bytes())

    def test_current_firmware_variant_label_is_explicit(self):
        formatter = self.env['format_firmware_label']
        self.assertEqual(formatter('CARTOGRAPHER 6.3.0'), 'CARTOGRAPHER 6.3.0')
        for variant in ('Full', 'Lite'):
            self.assertEqual(formatter('CARTOGRAPHER 6.3.0', variant), f'CARTOGRAPHER 6.3.0 ({variant})')
        self.assertEqual(formatter('CARTOGRAPHER v4 6.2.0'),
                         'CARTOGRAPHER v4 6.2.0 (Full)')
        self.assertEqual(formatter('CARTOGRAPHER v4 6.2.0 Lite'),
                         'CARTOGRAPHER v4 6.2.0 (Lite)')


if __name__ == '__main__':
    unittest.main()
