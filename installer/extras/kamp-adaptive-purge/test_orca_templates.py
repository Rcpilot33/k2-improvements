"""Static contracts for the captured Orca 2.4.2 plate names and start paths.

These are not a substitute for slicing or physical printer validation.
"""
from pathlib import Path
import re
import shlex
import unittest


ROOT = Path(__file__).resolve().parents[3]
TEMPLATES = Path(__file__).with_name("slicer-templates")
PLATES = [
    ("Cool Plate", "orca_cool_plate"),
    ("Engineering Plate", "orca_engineering"),
    ("High Temp Plate", "high_temp"),
    ("Textured PEI Plate", "textured_pei"),
    ("Textured Cool Plate", "orca_textured_cool"),
    ("Supertack Plate", "orca_supertack"),
]


class OrcaTemplateTests(unittest.TestCase):
    def test_change_filament_guards_lift_and_model_park(self):
        for model, park_y in (("k2-standard", 140), ("k2-pro", 160), ("k2-plus", 245)):
            with self.subTest(model=model):
                code = (TEMPLATES / model / "orca-change-filament.gcode").read_text()
                commands = [line.split(";", 1)[0].strip() for line in code.splitlines()]
                expected = ["{if layer_num >= 0}", "G2 Z{z_after_toolchange + 0.4} I0.86 J0.86 P1 F10000"]
                if model != "k2-plus":
                    expected.extend(['{if print_sequence == "by object"}',
                                     "G0 Z{max_layer_z + 0.8} F900", "{endif}"])
                expected.extend([f"G1 X0 Y{park_y} F30000", "{endif}"])
                self.assertEqual(commands, expected)

    def templates(self, pattern, count):
        for model in ("k2-plus", "k2-pro"):
            files = sorted((TEMPLATES / model).glob(pattern))
            self.assertEqual(len(files), count, model)
            yield from files

    def test_four_variants_have_correct_material_temperature_and_purge_contract(self):
        for path in self.templates("orca-start-material-*.gcode", 4):
            code = path.read_text()
            kamp = path.stem.endswith("-kamp")
            surface = "surface-profiles" in path.stem
            with self.subTest(template=path.relative_to(TEMPLATES)):
                starts = [line for line in code.splitlines() if line.startswith("START_PRINT ")]
                self.assertEqual(len(starts), 7 if surface else 1)
                for line in starts:
                    self.assertIn("CHAMBER_TEMP=[overall_chamber_temperature]", line)
                    self.assertIn('MATERIAL="{filament_type[initial_tool]}"', line)
                    self.assertEqual("SURFACE=" in line, surface)
                self.assertNotIn("multicolor_method", code)
                self.assertEqual(code.count("T[initial_no_support_extruder]"), 1)
                self.assertEqual(code.count("LINE_PURGE"), int(kamp))
                self.assertEqual("G1 X150 Y0 E15 F6000" in code, not kamp)
                purge = "LINE_PURGE" if kamp else "G1 X0 Y0 E15 F6000"
                self.assertLess(code.index("M109 S[nozzle_temperature_initial_layer]"), code.index(purge))
                self.assertLess(code.index("M83"), code.index(purge))

    def test_standard_templates_respect_spacers_and_stock_travel(self):
        paths = sorted((TEMPLATES / "k2-standard").glob("*-start-material-*.gcode"))
        self.assertEqual(len(paths), 8)
        for path in paths:
            code = path.read_text()
            with self.subTest(template=path.name):
                starts = [line for line in code.splitlines() if line.startswith("START_PRINT ")]
                self.assertTrue(starts)
                for line in starts:
                    self.assertIn('MATERIAL="{filament_type[initial_tool]}"', line)
                    self.assertNotIn("CHAMBER_TEMP", line)
                    self.assertEqual("SURFACE=" in line, "surface-profiles" in path.stem)
                self.assertEqual(code.count("T[initial_no_support_extruder]"), 1)
                self.assertNotIn("M8200", code)
                kamp = path.stem.endswith("-kamp")
                self.assertEqual(code.count("LINE_PURGE"), int(kamp))
                self.assertEqual(code.count("_K2_STANDARD_FIXED_PURGE"), int(not kamp))
                self.assertNotRegex(code, r"(?m)^G[01] .*\b[XY]")
                purge = "LINE_PURGE" if kamp else "_K2_STANDARD_FIXED_PURGE SLICER="
                self.assertLess(code.index("M109 S[nozzle_temperature_initial_layer]"), code.index(purge))
                if not kamp:
                    args = ("ORCA" if path.name.startswith("orca-") else
                            "CREALITY FEED={filament_max_volumetric_speed[initial_extruder]/0.3*60}")
                    self.assertEqual(code.strip().splitlines()[-1], purge + args)

    def test_pro_stock_start_moves_and_purge(self):
        tool = "T[initial_no_support_extruder]"
        prepare = [tool, "M109 S[nozzle_temperature_initial_layer]", "M204 S2000", "G1 Z3 F600", "M83"]
        fixed_purge = [
            "G1 Y150 F12000", "G1 X0 F12000", "G1 Z0.2 F600", "G1 X0 Y150 F6000",
            "G1 X0 Y0 E15 F6000", "G1 X150 Y0 E15 F6000", "G92 E0", "G1 Z1 F600",
        ]
        for path in (TEMPLATES / "k2-pro").glob("orca-start-material-*.gcode"):
            with self.subTest(template=path.name):
                lines = path.read_text().splitlines()
                purge = ["LINE_PURGE"] if path.stem.endswith("-kamp") else fixed_purge
                self.assertEqual(lines[lines.index(tool):], prepare + purge)

    def test_all_orca_and_creality_start_branches_quote_material_values(self):
        for path in self.templates("*-start-material-*.gcode", 8):
            starts = [line for line in path.read_text().splitlines() if line.startswith("START_PRINT ")]
            self.assertTrue(starts, path.name)
            for line in starts:
                for material in ("PLA", "PETG", "PLA+ 2.0", "PETG-CF", "Support for PLA"):
                    with self.subTest(template=path.name, start=line, material=material):
                        self.assertIn('MATERIAL="{filament_type[initial_tool]}"', line)
                        rendered = line.replace("{filament_type[initial_tool]}", material)
                        rendered = rendered.replace("[nozzle_temperature_initial_layer]", "220")
                        rendered = rendered.replace("[bed_temperature_initial_layer_single]", "55")
                        rendered = rendered.replace("[overall_chamber_temperature]", "35")
                        args = dict(token.split("=", 1) for token in shlex.split(rendered)[1:])
                        self.assertEqual(args["MATERIAL"], material)
                        self.assertEqual(args["EXTRUDER_TEMP"], "220")
                        self.assertEqual(args["BED_TEMP"], "55")
                        self.assertEqual(args["CHAMBER_TEMP"], "35")

    def test_both_surface_variants_use_exact_captured_names_and_default(self):
        for path in self.templates("orca-start-material-surface-profiles*.gcode", 2):
            code = path.read_text()
            mapping = re.findall(r'\{(?:if|elsif) curr_bed_type == "([^"]+)"\}\nSTART_PRINT [^\n]* SURFACE=(\w+)', code)
            self.assertEqual(mapping, PLATES)
            self.assertRegex(code, r"\{else\}\nSTART_PRINT [^\n]* SURFACE=default\n\{endif\}")

    def test_selectors_use_same_model_names_as_templates(self):
        config = (ROOT / "installer/extras/cartographer-macros/cartographer_macros.cfg").read_text()
        for index, (_plate, model) in enumerate(PLATES, 1):
            section = re.search(r"\[gcode_macro A16_CARTO_SELECT_ORCA_0" + str(index) + r"_[^\]]+\]([^\[]+)", config)
            self.assertIsNotNone(section)
            self.assertIn("VALUE=\"'" + model + "'\"", section[1])

    def test_no_carto_profile_contract_has_no_plate_allowlist(self):
        code = (ROOT / "features/macros/bed_mesh/bed_mesh.cfg").read_text()
        for name in ("_CREATE_MESH", "MESH_IF_NEEDED"):
            section = code.split("[gcode_macro " + name + "]", 1)[1].split("[gcode_macro", 1)[0]
            self.assertIn("params.SURFACE|default('')|string|lower", section)
            self.assertIn("PROFILE_NAME = SURFACE + '_' + BED_TEMP|string + 'c_' + CHAMBER_TEMP|string + 'c'", section)
        start = (ROOT / "features/macros/start_print/start_print.cfg").read_text()
        self.assertIn("SURFACE={SURFACE}", start)
        wrapper = (ROOT / "installer/extras/surface-selection-wrapper/install.sh").read_text()
        self.assertIn("CARTOGRAPHER_SCAN_MODEL LOAD={SURFACE}", wrapper)
        self.assertIn("CARTOGRAPHER_TOUCH_MODEL LOAD={SURFACE}", wrapper)


if __name__ == "__main__":
    unittest.main()
