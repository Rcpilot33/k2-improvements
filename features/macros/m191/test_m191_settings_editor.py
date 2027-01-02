import importlib.util
import pathlib
import tempfile
import unittest
from unittest.mock import Mock


HERE = pathlib.Path(__file__).parent
SPEC = importlib.util.spec_from_file_location(
    "k2_m191_settings_editor", HERE / "k2_m191_settings_editor.py"
)
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


def sample_text():
    return """# user values\n[gcode_macro _START_PRINT_VARS]\nvariable_heat_soak: 4\ngcode:\n\n[gcode_macro _M191_VARS]\nvariable_bed_assist_enabled: 1\nvariable_bed_assist_trigger_delta: 3.0\nvariable_bed_assist_bed_target: 105.0\nvariable_bed_assist_degrees_above_commanded: 0.0\nvariable_bed_assist_z_height: 195.0\nvariable_circulation_fan_speed: 15.0\nvariable_circulation_fan_high_speed: 100.0\nvariable_circulation_fan_low_seconds: 45.0\nvariable_circulation_fan_high_seconds: 20.0\nvariable_bed_restore_z_height: 30.0\nvariable_bed_restore_side_fan_speed: 100.0\nvariable_chamber_fan_margin: 2.0\nvariable_bed_restore_tolerance: 5.0\nvariable_chamber_wait_max_delta: 5.0\ngcode:\n\n[other]\nvalue: keep\n"""


class ParseAndRewriteTests(unittest.TestCase):
    def test_parses_all_settings(self):
        values = MODULE.parse_settings(sample_text())
        self.assertEqual(values["bed_assist_enabled"], 1.0)
        self.assertEqual(values["bed_assist_z_height"], 195.0)
        self.assertEqual(values["circulation_fan_speed"], 15.0)
        self.assertEqual(values["circulation_fan_high_seconds"], 20.0)
        self.assertEqual(values["heat_soak"], 4.0)

    def test_rewrites_only_m191_values(self):
        values = MODULE.parse_settings(sample_text())
        values["bed_assist_enabled"] = 0
        values["bed_assist_z_height"] = 220
        values["circulation_fan_speed"] = 40
        values["heat_soak"] = 10
        updated = MODULE.rewrite_settings(sample_text(), values)
        self.assertIn("variable_bed_assist_enabled: 0\n", updated)
        self.assertIn("variable_bed_assist_z_height: 220.0\n", updated)
        self.assertIn("variable_circulation_fan_speed: 40.0\n", updated)
        self.assertIn("variable_heat_soak: 10.0\n", updated)
        self.assertIn("[other]\nvalue: keep\n", updated)

    def test_enforces_exclusive_and_inclusive_ranges(self):
        self.assertEqual(MODULE.validate_value("bed_assist_trigger_delta", 0), 0)
        with self.assertRaises(ValueError):
            MODULE.validate_value("bed_restore_tolerance", 0)
        with self.assertRaises(ValueError):
            MODULE.validate_value("bed_assist_z_height", 331)
        with self.assertRaises(ValueError):
            MODULE.validate_value("bed_assist_enabled", 0.5)
        with self.assertRaises(ValueError):
            MODULE.validate_value("circulation_fan_low_seconds", 0)
        with self.assertRaises(ValueError):
            MODULE.validate_value("heat_soak", 121)

    def test_heat_soak_is_only_read_from_start_print_section(self):
        duplicate = sample_text().replace(
            "variable_chamber_wait_max_delta: 5.0\n",
            "variable_chamber_wait_max_delta: 5.0\nvariable_heat_soak: 99\n",
        )
        values = MODULE.parse_settings(duplicate)
        self.assertEqual(values["heat_soak"], 4.0)

    def test_high_circulation_speed_cannot_be_below_low_speed(self):
        values = MODULE.parse_settings(sample_text())
        values["circulation_fan_high_speed"] = 10
        with self.assertRaisesRegex(ValueError, "must be at least"):
            MODULE.rewrite_settings(sample_text(), values)

    def test_formats_integer_and_fractional_values(self):
        self.assertEqual(MODULE.format_value("bed_assist_z_height", 195), "195.0")
        self.assertEqual(MODULE.format_value("bed_assist_z_height", 195.5), "195.5")

    def test_atomic_write_replaces_file(self):
        with tempfile.TemporaryDirectory() as directory:
            path = pathlib.Path(directory) / "overrides.cfg"
            path.write_text(sample_text())
            MODULE.write_atomic(str(path), "replacement\n")
            self.assertEqual(path.read_text(), "replacement\n")


class FakeCommand:
    def __init__(self):
        self.messages = []

    def error(self, message):
        return RuntimeError(message)

    def respond_info(self, message):
        self.messages.append(message)


class FakeGcode:
    def __init__(self):
        self.commands = {}
        self.actions = []
        self.scripts = []

    def register_command(self, name, handler, **kwargs):
        self.commands[name] = handler

    def respond_raw(self, message):
        self.actions.append(message)

    def run_script_from_command(self, script):
        self.scripts.append(script)


class FakeMacro:
    def __init__(self, variables):
        self.variables = variables


class FakePrinter:
    def __init__(self, objects):
        self.objects = objects

    def lookup_object(self, name, default=None):
        return self.objects.get(name, default)


class FakeConfig:
    def __init__(self, printer, path):
        self.printer = printer
        self.path = path

    def get_printer(self):
        return self.printer

    def get(self, name, default=None):
        return str(self.path) if name == "overrides_path" else default


class LiveSaveTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = pathlib.Path(self.directory.name) / "overrides.cfg"
        self.path.write_text(sample_text())
        self.gcode = FakeGcode()
        values = MODULE.parse_settings(sample_text())
        self.m191 = FakeMacro({key: value for key, value in values.items() if key != "heat_soak"})
        self.start_print = FakeMacro({"heat_soak": values["heat_soak"]})
        self.printer = FakePrinter({
            "gcode": self.gcode,
            MODULE.SECTION_NAME: self.m191,
            MODULE.START_PRINT_SECTION_NAME: self.start_print,
        })
        self.editor = MODULE.K2M191SettingsEditor(FakeConfig(self.printer, self.path))
        self.command = FakeCommand()
        self.editor.cmd_open(self.command)

    def change(self, key, value):
        next(item for item in self.editor.settings if item["key"] == key)["current"] = value

    def test_save_updates_both_live_macros_and_file_without_restart(self):
        self.change("bed_assist_bed_target", 110.0)
        self.change("heat_soak", 8.0)
        self.editor.cmd_save(self.command)
        self.assertEqual(self.m191.variables["bed_assist_bed_target"], 110.0)
        self.assertEqual(self.start_print.variables["heat_soak"], 8.0)
        self.assertEqual(MODULE.parse_settings(self.path.read_text())["heat_soak"], 8.0)
        self.assertEqual(MODULE.parse_settings(self.path.read_text())["bed_assist_bed_target"], 110.0)
        self.assertEqual(self.gcode.scripts, [])
        self.assertIn("no restart needed", self.command.messages[-1])

    def test_missing_live_variable_does_not_write_file(self):
        self.change("heat_soak", 8.0)
        del self.start_print.variables["heat_soak"]
        with self.assertRaisesRegex(RuntimeError, "nothing was saved"):
            self.editor.cmd_save(self.command)
        self.assertEqual(self.path.read_text(), sample_text())

    def test_both_soaks_and_standard_only_target(self):
        text = sample_text().replace("variable_heat_soak: 4",
                                     "variable_heat_soak: 4\nvariable_bed_mesh_soak: 5 # mesh")
        text = text.replace("variable_bed_assist_enabled: 1",
                            "variable_bed_assist_enabled: 0\nvariable_standard_chamber_target: 0")
        self.path.write_text(text)
        self.start_print.variables["bed_mesh_soak"] = 5
        self.editor.cmd_open(self.command)
        self.assertNotIn("standard_chamber_target", [item["key"] for item in self.editor.settings])
        self.assertTrue(any("Mesh Heat Soak|5.0" in line for line in self.gcode.actions))
        self.change("bed_mesh_soak", 12)
        self.editor.cmd_save(self.command)
        self.assertEqual(self.start_print.variables["bed_mesh_soak"], 12)
        self.assertEqual(self.path.read_text(), text.replace("5 # mesh", "12.0 # mesh"))
        self.printer.objects["k2_standard_bed_assist"] = object()
        self.printer.objects["gcode_macro _K2_PRO_FINAL_Z_HOME"] = FakeMacro({})
        self.printer.objects["toolhead"] = Mock()
        self.printer.objects["toolhead"].get_status.return_value = {"axis_maximum": [262, 262, 270]}
        self.printer.get_reactor = Mock()
        self.m191.variables["standard_chamber_target"] = 0
        self.editor.cmd_open(self.command)
        self.change("standard_chamber_target", 38)
        self.change("bed_assist_bed_target", 101)
        with self.assertRaisesRegex(RuntimeError, "printer limit"):
            self.editor.cmd_save(self.command)
        self.change("bed_assist_bed_target", 100)
        self.editor.cmd_save(self.command)
        self.assertEqual(self.m191.variables["standard_chamber_target"], 38)
        self.assertEqual(self.gcode.scripts, [])
        for key, invalid in (("bed_mesh_soak", 121), ("standard_chamber_target", 41)):
            with self.assertRaises(ValueError):
                MODULE.validate_value(key, invalid)

    def test_pro_editor_exposes_and_enforces_actual_z_limit(self):
        self.printer.objects["gcode_macro _K2_PRO_FINAL_Z_HOME"] = FakeMacro({})
        self.printer.objects["toolhead"] = Mock()
        self.printer.objects["toolhead"].get_status.return_value = {"axis_maximum": [302, 302, 303, 0]}
        self.printer.get_reactor = Mock()
        self.editor.cmd_open(self.command)
        for key in ("bed_assist_z_height", "bed_restore_z_height"):
            index = next(i for i, item in enumerate(self.editor.settings) if item["key"] == key)
            self.assertTrue(any(key in line and "|303|" in line for line in self.gcode.actions))
            self.command.get_int = lambda *args, **kwargs: index
            self.command.get_float = lambda *args: 304.0
            with self.assertRaisesRegex(RuntimeError, "Z limit"):
                self.editor.cmd_stage(self.command)
        self.change("bed_restore_z_height", 304)
        with self.assertRaisesRegex(RuntimeError, "printer limit"):
            self.editor.cmd_save(self.command)
        self.assertEqual(self.path.read_text(), sample_text())

    def test_external_change_prevents_file_and_live_update(self):
        self.change("bed_assist_bed_target", 110.0)
        self.path.write_text(sample_text() + "# external change\n")
        with self.assertRaisesRegex(RuntimeError, "changed while the editor was open"):
            self.editor.cmd_save(self.command)
        self.assertEqual(self.m191.variables["bed_assist_bed_target"], 105.0)

    def test_no_changes_close_without_restart(self):
        self.editor.cmd_save(self.command)
        self.assertIsNone(self.editor.settings)
        self.assertEqual(self.gcode.scripts, [])

    def test_stc_drop_uses_each_printers_z_limit_and_saves_to_native_setting(self):
        screws = Mock(bed_drop_distance=200.0)
        self.printer.objects["screws_tilt_adjust"] = screws
        toolhead = self.printer.objects["toolhead"] = Mock()
        self.printer.get_reactor = Mock()
        for z_max, new_drop in ((303, 0), (350, 325)):
            with self.subTest(z_max=z_max):
                self.path.write_text(sample_text() + "[screws_tilt_adjust]\nbed_drop_distance: 200 # mm\n")
                toolhead.get_status.return_value = {"axis_maximum": [0, 0, z_max]}
                self.editor.cmd_open(self.command)
                index = next(i for i, item in enumerate(self.editor.settings) if item["key"] == "bed_drop_distance")
                self.assertTrue(any("STC Bed Drop|200.0|0.0|%s|" % (z_max - 0.5) in line
                                    for line in self.gcode.actions))
                self.command.get_int = lambda *args, **kwargs: index
                self.command.get_float = lambda *args: z_max
                with self.assertRaisesRegex(RuntimeError, "Z limit"):
                    self.editor.cmd_stage(self.command)
                self.command.get_float = lambda *args: new_drop
                self.editor.cmd_stage(self.command)
                self.editor.cmd_save(self.command)
                self.assertEqual(screws.bed_drop_distance, new_drop)
                self.assertIn("bed_drop_distance: %.1f # mm" % new_drop, self.path.read_text())

    def test_invalid_combination_does_not_write_or_update(self):
        self.change("circulation_fan_high_speed", 10.0)
        with self.assertRaisesRegex(RuntimeError, "must be at least"):
            self.editor.cmd_save(self.command)
        self.assertEqual(self.path.read_text(), sample_text())
        self.assertEqual(self.m191.variables["circulation_fan_high_speed"], 100.0)


if __name__ == "__main__":
    unittest.main()
