#!/usr/bin/env python3
"""Render native START_PRINT/mesh branches without contacting a printer."""

import pathlib
import re
import shlex
import unittest

import jinja2


HERE = pathlib.Path(__file__).resolve().parent
MIGRATION_ID = "prtouch-final-z-after-tilt-v1"


def macro_body(path, name):
    text = path.read_text(encoding="utf-8")
    section = text.split("[gcode_macro %s]" % name, 1)[1]
    section = re.split(r"^\[", section, maxsplit=1, flags=re.MULTILINE)[0]
    return section.split("gcode:", 1)[1]


def context(*, cartographer=False, existing_mesh=False, plate_aware=True):
    printer = {
        "gcode_macro _START_PRINT_VARS": {
            "carto_final_z_mode": "touch", "heat_soak": 0,
            "bed_mesh_soak": 0, "offset_petg": 0, "offset_default": 0,
        },
        "gcode_macro _M191_VARS": {"chamber_fan_margin": 2},
        "toolhead": {"homed_axes": "xyz"},
        "bed_mesh": {"profiles": {}},
        "configfile": {"settings": {"bed_mesh": {
            "adaptive_margin": 0, "mesh_min": [5, 5], "mesh_max": [345, 345],
        }}},
        "k2_prtouch_global_z": {},
        "k2_material_z_offset_editor": {},
    }
    if cartographer:
        printer["cartographer"] = {}
    if plate_aware:
        printer["gcode_macro _PLATE_AWARE_MESH"] = {}
    profile = ("high_temp_" if plate_aware else "") + "70.0c_30.0c"
    if existing_mesh:
        printer["bed_mesh"]["profiles"][profile] = {}
    return {
        "printer": printer,
        "params": {"BED_TEMP": "70", "CHAMBER_TEMP": "30",
                   "EXTRUDER_TEMP": "240", "MATERIAL": "PETG",
                   "SURFACE": "high_temp" if plate_aware else ""},
        "action_raise_error": lambda message: (_ for _ in ()).throw(
            AssertionError(message)),
    }


def render(body, ctx):
    env = jinja2.Environment(variable_start_string="{", variable_end_string="}")
    return [line.split("#", 1)[0].strip()
            for line in env.from_string(body).render(ctx).splitlines()
            if line.split("#", 1)[0].strip()]


class StandardFixedPurgeTests(unittest.TestCase):
    body = macro_body(HERE / "k2_standard_purge.cfg", "_K2_STANDARD_FIXED_PURGE")

    def purge(self, minimum, *, live=None, slicer="ORCA", feed=2400,
              axes="xyz", hot=True, xmax=262, ymax=262, cartographer=False):
        ctx = context(cartographer=cartographer)
        ctx["params"] = {"SLICER": slicer, "FEED": feed}
        printer = ctx["printer"]
        printer["configfile"]["settings"]["stepper_y"] = {"position_min": minimum}
        printer["toolhead"] = {
            "homed_axes": axes,
            "axis_minimum": dict(x=-7.3, y=minimum if live is None else live, z=-10),
            "axis_maximum": dict(x=xmax, y=ymax, z=270),
        }
        printer["extruder"] = {"can_extrude": hot}
        return render(self.body, ctx)

    def test_no_carto_jimmyv_stranula_and_stricter_limits(self):
        for carto, minimum, live, front in (
            (False, -3.0, -3.0, 0.0), (True, -3.0, -3.0, 0.0),
            (True, 2.8, 2.8, 2.8), (True, 2.8, -3.0, 2.8),
            (True, 2.8, 4.25, 4.25),
        ):
            for slicer in ("ORCA", "CREALITY"):
                with self.subTest(carto=carto, minimum=minimum, live=live, slicer=slicer):
                    moves = self.purge(minimum, live=live, cartographer=carto, slicer=slicer)
                    prime = ["G1 E0.8 F300"] if slicer == "CREALITY" else []
                    extrusion = "E9 F2400.0" if prime else "E15 F6000"
                    self.assertEqual(moves, [
                        "G90", "M83", "G1 Z3 F600", "G1 Y150 F12000",
                        "G1 X0 F12000", "G1 Z0.2 F600", *prime,
                        f"G1 X0 Y{front} {extrusion}", f"G1 X150 Y{front} {extrusion}",
                        "G92 E0", "G1 Z1 F600",
                    ])

    def test_refuses_invalid_purge_before_motion(self):
        for args in (dict(axes="xy"), dict(hot=False), dict(xmax=149), dict(ymax=149),
                     dict(live=150), dict(slicer="CREALITY", feed=0), dict(slicer="")):
            with self.subTest(args=args), self.assertRaises(AssertionError):
                self.purge(2.8, **args)


def expand_mesh(commands, ctx):
    result = []
    for command in commands:
        parts = shlex.split(command)
        if parts[0] in ("MESH_IF_NEEDED", "_CREATE_MESH"):
            nested = dict(ctx, params=dict(part.split("=", 1) for part in parts[1:]))
            body = macro_body(HERE.parent / "bed_mesh" / "bed_mesh.cfg", parts[0])
            result.extend(expand_mesh(render(body, nested), nested))
        else:
            result.append(command)
    return result


class NativeZReferenceTests(unittest.TestCase):
    def test_adaptive_macros_allow_kamp_margin_and_persistent_toggle(self):
        path = (HERE.parents[2] / "installer/extras/prtouch-adaptive-mesh"
                / "prtouch_adaptive_mesh.cfg")
        ctx = context()
        ctx["printer"]["gcode_macro _KAMP_Settings"] = {"purge_margin": 9}
        self.assertEqual(render(macro_body(path, "_PRTOUCH_ADAPTIVE_MESH"), ctx),
                         ["K2_PRTOUCH_ADAPTIVE MARGIN=10.5"])
        for current, target in ((True, "SAVED"), (False, "ADAPTIVE")):
            ctx["printer"]["k2_prtouch_mesh"] = {"adaptive": current}
            self.assertEqual(render(macro_body(path, "PR_TOUCH_MESH_TOGGLE"), ctx),
                             ["K2_PRTOUCH_MESH_MODE MODE=" + target])
        self.assertEqual(render(macro_body(path, "PR_TOUCH_MESH_MODE"), ctx),
                         ["K2_PRTOUCH_MESH_MODE MODE=STATUS"])
        for mode in ("STATUS", "ADAPTIVE", "SAVED"):
            self.assertEqual(render(macro_body(path, "PR_TOUCH_MESH_" + mode), ctx),
                             ["K2_PRTOUCH_MESH_MODE MODE=" + mode])

    def test_adaptive_plus_finishes_tilt_then_homes_z_before_probing(self):
        ctx = context(existing_mesh=True)
        ctx["printer"]["k2_prtouch_mesh"] = {"adaptive": True}
        ctx["printer"]["gcode_macro _START_PRINT_VARS"]["bed_mesh_soak"] = 5
        body = macro_body(HERE / "start_print.cfg", "START_PRINT")
        cmds = render(body, ctx)
        mesh = cmds.index("_PRTOUCH_ADAPTIVE_MESH")
        tilt = cmds.index("Z_TILT_ADJUST")
        self.assertEqual(cmds[:tilt].count("G4 P60000"), 5)
        self.assertIn("BOX_NOZZLE_CLEAN", cmds[tilt:mesh])
        self.assertEqual(cmds[mesh-2:mesh], ["G28 Z", "BED_MESH_CLEAR"])
        self.assertIn("K2_PRTOUCH_GLOBAL_Z_APPLY SURFACE=high_temp", cmds[mesh:])
        self.assertFalse(any(c.startswith(("BED_MESH_PROFILE", "MESH_IF_NEEDED", "SAVE_CONFIG"))
                             for c in cmds))
        ctx["params"]["SOAK_TIME"] = "0"
        self.assertNotIn("G4 P60000", render(body, ctx))

    def test_saved_mode_and_cartographer_match_existing_workflows(self):
        body = macro_body(HERE / "start_print.cfg", "START_PRINT")
        for carto in (True, False):
            ctx = context(existing_mesh=True, cartographer=carto)
            original = render(body, ctx)
            ctx["printer"]["k2_prtouch_mesh"] = {"adaptive": carto}
            self.assertEqual(render(body, ctx), original)

    def start_commands(self, **options):
        ctx = context(**options)
        return expand_mesh(render(macro_body(HERE / "start_print.cfg", "START_PRINT"),
                                  ctx), ctx)

    def test_saved_and_new_native_meshes_both_finish_with_clean_home(self):
        for plate_aware in (False, True):
            for existing_mesh in (False, True):
                with self.subTest(plate_aware=plate_aware, existing_mesh=existing_mesh):
                    commands = self.start_commands(plate_aware=plate_aware,
                                                   existing_mesh=existing_mesh)
                    home = max(i for i, cmd in enumerate(commands) if cmd == "G28 Z")
                    self.assertEqual(commands[home-2:home+2], [
                        "BOX_NOZZLE_CLEAN", "M109 S140", "G28 Z", "BED_MESH_CLEAR",
                    ])
                    self.assertLess(max(i for i, cmd in enumerate(commands)
                                        if cmd == "Z_TILT_ADJUST"), home)
                    load = next(i for i, cmd in enumerate(commands)
                                if cmd.startswith("BED_MESH_PROFILE LOAD="))
                    apply = next(i for i, cmd in enumerate(commands)
                                 if cmd.startswith("K2_PRTOUCH_GLOBAL_Z_APPLY"))
                    self.assertLess(home, load)
                    self.assertLess(load, apply)
                    self.assertLess(apply, commands.index("M109 S240.0"))
                    self.assertEqual(commands.count("K2_MATERIAL_Z_APPLY MATERIAL=\"PETG\""), 1)
                    calibration = [cmd for cmd in commands
                                   if cmd.startswith("BED_MESH_CALIBRATE")]
                    self.assertEqual(len(calibration), 0 if existing_mesh else 1)
                    profile = ("high_temp_" if plate_aware else "") + "70.0c_30.0c"
                    self.assertIn("BED_MESH_PROFILE LOAD=" + profile, commands)

    def test_native_first_post_soak_home_waits_for_140_and_clears_default(self):
        commands = self.start_commands(existing_mesh=True)
        home = commands.index("G28 Z")
        self.assertEqual(commands[home-1:home+2], [
            'STATUS_MSG PREFIX="[START_PRINT]:" MSG="Rehoming Z after reaching bedtemp/soak"',
            "G28 Z", "BED_MESH_CLEAR",
        ])
        self.assertIn("M109 S140", commands[:home])
        self.assertLess(home, commands.index("Z_TILT_ADJUST"))

    def test_standalone_native_mesh_creation_clears_mesh_before_tilt(self):
        commands = render(macro_body(HERE.parent / "bed_mesh" / "bed_mesh.cfg",
                                     "_CREATE_MESH"), context())
        tilt = commands.index("Z_TILT_ADJUST")
        self.assertEqual(commands[tilt-1:tilt+5], [
            "BED_MESH_CLEAR", "Z_TILT_ADJUST", "BOX_NOZZLE_CLEAN",
            "M109 S140", "G28 Z", "BED_MESH_CLEAR",
        ])
        self.assertLess(tilt + 5, next(i for i, cmd in enumerate(commands)
                                     if cmd.startswith("BED_MESH_CALIBRATE")))

    def test_cartographer_startup_keeps_its_existing_homing_sequence(self):
        for mode in ("touch", "scan"):
            with self.subTest(mode=mode):
                ctx = context(cartographer=True)
                ctx["printer"]["gcode_macro _START_PRINT_VARS"]["carto_final_z_mode"] = mode
                commands = render(macro_body(HERE / "start_print.cfg", "START_PRINT"), ctx)
                home = commands.index("G28 Z")
                self.assertNotIn("M109 S140", commands[:home])
                self.assertEqual(commands.count("G28 Z"), 1)
                self.assertNotIn("BED_MESH_CLEAR", commands)
                self.assertEqual(commands.count("BOX_NOZZLE_CLEAN"), 1)
                final_home = "_CARTOGRAPHER_%s_HOME_WITH_TEMPS" % mode.upper()
                clean = commands.index("BOX_NOZZLE_CLEAN")
                self.assertEqual(commands[clean+1], final_home)
                self.assertIn("Z_TILT_ADJUST", commands[:clean])
                self.assertEqual(commands[commands.index("M109 S240.0")+1], "G0 Y350")
                self.assertFalse(any(cmd.startswith("K2_PRTOUCH_GLOBAL_Z_APPLY")
                                     for cmd in commands))

    def test_cartographer_create_mesh_retains_its_old_order(self):
        commands = render(macro_body(HERE.parent / "bed_mesh" / "bed_mesh.cfg",
                                     "_CREATE_MESH"), context(cartographer=True))
        tilt = commands.index("Z_TILT_ADJUST")
        self.assertEqual(commands[tilt:tilt+3], [
            "Z_TILT_ADJUST", "G28 Z", "BOX_NOZZLE_CLEAN",
        ])
        self.assertNotIn("BED_MESH_CLEAR", commands)

    def test_fix_has_one_macros_migration_independent_of_atc(self):
        catalog = (HERE.parents[2] / "installer" / "migrations" / "catalog.sh").read_text(
            encoding="utf-8")
        entries = [line for line in catalog.splitlines()
                   if line.startswith(MIGRATION_ID + "|")]
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0].split("|", 3)[1:3], ["macros", "is_macros"])
        self.assertIn("recheck plate Z offsets", entries[0])


class ProStockProfileTests(unittest.TestCase):
    def test_carto_home_uses_the_reference_in_machine_coordinates(self):
        path = HERE.parents[1] / "cartographer" / "home_z_pro.cfg"
        ctx = context(cartographer=True)
        ctx["printer"].update({
            "gcode_macro xyz_ready": {"x_ready": 1, "y_ready": 1},
            "print_stats": {"z_pos": 265},
            "toolhead": {"position": {"x": 124.25, "y": 329.5}},
        })
        ctx["printer"]["configfile"]["settings"]["bed_mesh"]["zero_reference_position"] = [150, 150]
        commands = render(macro_body(path, "_HOME_Z"), ctx)
        self.assertEqual(commands, [
            "_IF_HOME_Z", "FORCE_MOVE STEPPER=stepper_z DISTANCE=-8 VELOCITY=10",
            "G91", "M204 S2000", "G1 X25.75 Y-179.5 F12000", "G90", "M204 S500",
            "G28 Z", "SET_GCODE_VARIABLE MACRO=xyz_ready VARIABLE=z_ready VALUE=1", "G1 Z5 F600",
        ])

    def pro_context(self, saved, prepared, axes):
        ctx = context(existing_mesh=saved, plate_aware=False)
        ctx["printer"].update({
            "prtouch_v3": {}, "gcode_macro _K2_PRO_FINAL_Z_HOME": {},
            "gcode_macro _K2_PRO_STOCK_START_PRINT": {},
            "gcode_macro START_PRINT": {"prepare": prepared},
            "toolhead": {"homed_axes": axes, "axis_maximum": [302, 302, 303, 0]},
        })
        return ctx

    def test_adaptive_pro_use_final_z_without_tilt(self):
        path = HERE / "start_print_pro.cfg"
        for prepared in (0, 1):
            ctx = self.pro_context(True, prepared, "xyz")
            printer = ctx["printer"]
            printer["k2_prtouch_mesh"] = {"adaptive": True}
            commands = render(macro_body(path, "_K2_PRO_STOCK_START_PRINT"), ctx)
            mesh = commands.index("_PRTOUCH_ADAPTIVE_MESH")
            self.assertEqual(commands[mesh-1], "_K2_PRO_FINAL_Z_HOME")
            self.assertEqual(render(macro_body(path, "_K2_PRO_FINAL_Z_HOME"), ctx)[-2:],
                             ["G28 Z", "BED_MESH_CLEAR"])
            self.assertFalse(any(c.startswith(("Z_TILT_ADJUST", "_CREATE_MESH",
                                               "BED_MESH_PROFILE", "SAVE_CONFIG"))
                                 for c in commands))

    def test_standard_assist_is_opt_in_before_soaking_and_probing(self):
        body = macro_body(HERE / "start_print_pro.cfg", "_K2_PRO_STOCK_START_PRINT")
        for enabled in (False, True):
            ctx = self.pro_context(False, 0, "")
            printer = ctx["printer"]
            printer["gcode_macro _K2_STANDARD"] = {}
            printer["k2_standard_bed_assist"] = {"enabled": enabled}
            printer["k2_prtouch_mesh"] = {"adaptive": True}
            del printer["gcode_macro _M191_VARS"]
            ctx["params"]["SOAK_TIME"] = "1"
            cmds = render(body, ctx)
            command = "_K2_STANDARD_BED_ASSIST BED=70.0"
            self.assertEqual(cmds.count(command), int(enabled))
            if enabled:
                self.assertLess(cmds.index("M190 S70.0"), cmds.index(command))
                self.assertLess(cmds.index(command), cmds.index("G4 P60000"))
                self.assertLess(cmds.index("G4 P60000"), cmds.index("_PRTOUCH_ADAPTIVE_MESH"))
            self.assertNotIn("chamber_heater", "\n".join(cmds))

    def test_standard_fan_only_single_z_startup(self):
        for probe in ("stock", "adaptive", "scan", "touch"):
            for target in ("0", "60"):
                with self.subTest(probe=probe, target=target):
                    ctx = self.pro_context(False, 0, "")
                    printer = ctx["printer"]
                    printer["gcode_macro _K2_STANDARD"] = {}
                    del printer["gcode_macro _M191_VARS"]
                    ctx["params"]["CHAMBER_TEMP"] = target
                    if probe == "adaptive":
                        printer["k2_prtouch_mesh"] = {"adaptive": True}
                        commands = render(macro_body(
                            HERE / "start_print_pro.cfg", "_K2_PRO_STOCK_START_PRINT"), ctx)
                        mesh = commands.index("_PRTOUCH_ADAPTIVE_MESH")
                        self.assertEqual(commands[mesh - 1], "_K2_PRO_FINAL_Z_HOME")
                        self.assertFalse(any(c.startswith(("BED_MESH_PROFILE", "SAVE_CONFIG",
                                                           "_CREATE_MESH")) for c in commands))
                    elif probe == "stock":
                        commands = expand_mesh(render(macro_body(
                            HERE / "start_print_pro.cfg", "_K2_PRO_STOCK_START_PRINT"), ctx), ctx)
                        self.assertIn("BED_MESH_PROFILE LOAD=70.0c_0.0c", commands)
                        self.assertIn("_K2_PRO_FINAL_Z_HOME", commands)
                    else:
                        del printer["prtouch_v3"]
                        printer["cartographer"] = {}
                        printer["gcode_macro _START_PRINT_VARS"]["carto_final_z_mode"] = probe
                        commands = render(macro_body(HERE / "start_print.cfg", "START_PRINT"), ctx)
                        self.assertIn("G0 Y260", commands)
                        self.assertIn(f"_CARTOGRAPHER_{probe.upper()}_HOME_WITH_TEMPS", commands)
                    self.assertIn("_K2_STANDARD", commands)
                    for cmd in commands:
                        self.assertNotIn("chamber_heater", cmd)
                        self.assertFalse(cmd.startswith(("M191 ", "Z_TILT_ADJUST")))
        fan = HERE.parent / "m191" / "m191_standard.cfg"
        self.assertIn("SET_TEMPERATURE_FAN_TARGET TEMPERATURE_FAN=chamber_fan TARGET=35",
                      render(macro_body(fan, "_K2_STANDARD"), ctx))
        ctx["params"] = {"S": 40}
        self.assertEqual(render(macro_body(fan, "M191"), ctx), ["M141 S40.0"])

    def test_stock_preparation_and_chute_handoff(self):
        pro = HERE / "start_print_pro.cfg"
        for saved in (True, False):
            for prepared, axes in ((0, ""), (0, "xyz"), (1, "xyz"), (1, "")):
                with self.subTest(saved=saved, prepared=prepared, axes=axes):
                    ctx = self.pro_context(saved, prepared, axes)
                    ctx["rawparams"] = 'MATERIAL="Hyper-PLA" BED_TEMP=70'
                    public = macro_body(HERE / "start_print.cfg", "START_PRINT")
                    self.assertEqual(render(public, ctx), ["_K2_PRO_STOCK_START_PRINT " + ctx["rawparams"]])
                    commands = expand_mesh(render(macro_body(pro, "_K2_PRO_STOCK_START_PRINT"), ctx), ctx)
                    skip = bool(prepared and axes == "xyz")
                    self.assertEqual("NOZZLE_CLEAR" in commands, not skip)
                    self.assertEqual("PRINT_PREPARE_CLEAR" in commands, bool(prepared))
                    if not skip:
                        self.assertLess(commands.index("G28"), commands.index("NOZZLE_CLEAR"))
                    self.assertEqual(commands.count("_K2_PRO_FINAL_Z_HOME"), int(not (saved and skip)))
                    self.assertEqual(commands.count("BED_MESH_CALIBRATE PROFILE=70.0c_30.0c"), int(not saved))
                    profile = "70.0c_30.0c"
                    lookup = commands.index(f'RESPOND MSG="Looking for {profile} ..."')
                    result = "exists ..." if saved else "does not exist, creating ..."
                    self.assertEqual(commands[lookup + 1], f'RESPOND MSG="{profile} {result}"')
                    load = commands.index("BED_MESH_PROFILE LOAD=" + profile)
                    self.assertLess(lookup + 1, load)
                    self.assertEqual(commands[load - 1],
                                     f'STATUS_MSG PREFIX="[START_PRINT]:" MSG="Loading bed mesh: {profile}..."')
                    self.assertEqual(commands[commands.index("M104 S240.0") - 1],
                                     'STATUS_MSG PREFIX="[START_PRINT]:" MSG="Setting extruder to 240.0°C..."')
                    self.assertEqual(commands[-1],
                                     'STATUS_MSG PREFIX="[START_PRINT]:" MSG="Start_Print macro has finished"')
                    self.assertNotIn("Z_TILT_ADJUST", commands)
                    self.assertFalse(any(re.match(r"G[01]\s+.*[XY]", cmd) for cmd in commands))
                    park = commands.index("BOX_GO_TO_EXTRUDE_POS")
                    self.assertLess(park, commands.index("M109 S240.0"))
                    self.assertIn("BOX_NOZZLE_CLEAN", commands[park:])
                    self.assertIn("SET_PIN PIN=board_dissipation_fan VALUE=1", commands[park:])
        self.assertEqual(render(macro_body(pro, "_K2_PRO_FINAL_Z_HOME"), ctx), [
            'STATUS_MSG PREFIX="[START_PRINT]:" MSG="Cleaning nozzle for final native Z home..."',
            "BOX_NOZZLE_CLEAN", "M109 S140",
            'STATUS_MSG PREFIX="[START_PRINT]:" MSG="Setting final native Z..."',
            "NEXT_HOMEZ_NACCU", "G28 Z", "BED_MESH_CLEAR",
        ])

    def test_pro_cartographer_preparation_and_purge_return(self):
        for mode in ("touch", "scan"):
            for chamber in (40.5, 41):
                ctx = self.pro_context(False, 1, "xyz")
                del ctx["printer"]["prtouch_v3"]
                ctx["printer"]["cartographer"] = {}
                ctx["printer"]["gcode_macro _START_PRINT_VARS"]["carto_final_z_mode"] = mode
                ctx["params"]["CHAMBER_TEMP"] = chamber
                commands = render(macro_body(HERE / "start_print.cfg", "START_PRINT"), ctx)
                self.assertIn("PRINT_PREPARE_CLEAR", commands)
                self.assertNotIn("Z_TILT_ADJUST", commands)
                self.assertNotIn("_K2_PRO_FINAL_Z_HOME", commands)
                self.assertEqual("M191 S41.0" in commands, chamber == 41)
                mesh = next(i for i, cmd in enumerate(commands) if cmd.startswith("BED_MESH_CALIBRATE"))
                final_z = commands.index("_CARTOGRAPHER_%s_HOME_WITH_TEMPS" % mode.upper())
                self.assertEqual(final_z > mesh, mode == "touch")
                self.assertEqual(commands[final_z-1], "BOX_NOZZLE_CLEAN")
                self.assertEqual(commands[commands.index("M109 S240.0")+1], "G0 Y300")
                standalone = render(macro_body(HERE.parent / "bed_mesh" / "bed_mesh.cfg", "_CREATE_MESH"), ctx)
                self.assertNotIn("Z_TILT_ADJUST", standalone)
                self.assertIn("G28 Z", standalone)

    def test_m191_respects_each_models_chamber_and_z_limits(self):
        path = HERE.parent / "m191" / "m191.cfg"
        defaults = dict(re.findall(r"^variable_(\w+): ([\d.]+)$",
                                   path.read_text(), re.MULTILINE))
        for pro, threshold, maximum in ((True, 40, 303), (False, 35, 330)):
            ctx = self.pro_context(True, 0, "xyz") if pro else context()
            ctx["printer"].update({
                "gcode_macro _M191_VARS": defaults.copy(),
                "temperature_sensor chamber_temp": {"temperature": 25},
                "heater_bed": {"temperature": 60, "target": 60},
            })
            for target in (35, 35.5, 36, 40, 40.5, 41):
                ctx["params"] = {"S": target}
                commands = render(macro_body(path, "M191"), ctx)
                waits = any(c.startswith("K2_M191_CIRCULATION_WAIT") for c in commands)
                self.assertEqual(waits, (int(target) if pro else target) > threshold, (pro, target))
            for key in ("bed_assist_z_height", "bed_restore_z_height"):
                values = ctx["printer"]["gcode_macro _M191_VARS"]
                values[key] = maximum
                render(macro_body(path, "M191"), ctx)
                values[key] = maximum + 1
                with self.assertRaisesRegex(AssertionError, key):
                    render(macro_body(path, "M191"), ctx)
                values[key] = defaults[key]


if __name__ == "__main__":
    unittest.main()
