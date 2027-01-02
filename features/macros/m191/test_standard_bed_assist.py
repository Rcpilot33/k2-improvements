"""Exercise Standard warmup with simulated temperatures and no hardware."""
import importlib.util
from pathlib import Path
import sys
import types
import unittest
from unittest.mock import Mock, patch


HERE = Path(__file__).parent
package = types.ModuleType("standard_assist_fixture")
package.__path__ = [str(HERE)]
with patch.dict(sys.modules, {package.__name__: package}):
    spec = importlib.util.spec_from_file_location(
        package.__name__ + ".k2_standard_bed_assist", HERE / "k2_standard_bed_assist.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)


class WarmupTests(unittest.TestCase):
    def setUp(self):
        self.settings = dict(bed_assist_enabled=1, standard_chamber_target=38,
                             bed_assist_trigger_delta=3, bed_assist_bed_target=100,
                             bed_assist_degrees_above_commanded=0, bed_assist_z_height=195,
                             circulation_fan_speed=15, circulation_fan_high_speed=100,
                             circulation_fan_low_seconds=2, circulation_fan_high_seconds=1,
                             chamber_fan_margin=2, bed_restore_z_height=30,
                             bed_restore_side_fan_speed=100, bed_restore_tolerance=5,
                             chamber_wait_max_delta=5)
        self.clock = 0
        self.sent = []
        self.bed = dict(temperature=80, target=80)
        self.chamber = dict(temperature=30, target=35)
        self.reactor = Mock()
        self.reactor.monotonic.side_effect = lambda: self.clock
        self.reactor.pause.side_effect = self.pause
        self.gcode = Mock()
        self.gcode.cancel_error = RuntimeError
        self.gcode.run_script_from_command.side_effect = self.run_command
        self.gcmd = Mock()
        self.gcmd.get_float.return_value = 80
        self.gcmd.error = RuntimeError
        self.objects = {"gcode": self.gcode, module.SECTION_NAME: Mock(variables=self.settings),
                        "gcode_macro _K2_PRO_STOCK_START_PRINT": Mock(in_script=True),
                        "gcode_macro _K2_STANDARD": object(), "prtouch_v3": object()}
        for name, data in (("print_stats", {"state": "printing"}),
                           ("k2_start_print_fast_stop", {"active": True}),
                           ("output_pin fan0", {"value": 0}), ("output_pin fan2", {"value": 0}),
                           ("heater_bed", self.bed), ("temperature_fan chamber_fan", self.chamber),
                           ("toolhead", {"homed_axes": "xyz", "axis_maximum": [262, 262, 270]})):
            self.objects[name] = Mock()
            self.objects[name].get_status.return_value = data
        self.stop = self.objects["k2_start_print_fast_stop"]
        self.stop.is_cancel_pending.return_value = False
        self.moves = self.objects["toolhead"].manual_move
        printer = Mock()
        printer.get_reactor.return_value = self.reactor
        printer.lookup_object.side_effect = self.objects.get
        printer.is_shutdown.return_value = False
        config = Mock()
        config.get_printer.return_value = printer
        self.assist = module.K2StandardBedAssist(config)
        self.assist.WARMUP_SECONDS = 6
        self.assist.RESTORE_SECONDS = 5

    def pause(self, t):
        self.clock = t
        return t

    def run_command(self, cmd):
        self.sent.append(cmd)
        if "HEATER=heater_bed" in cmd:
            self.bed["target"] = float(cmd.split("TARGET=")[1])
        if "TEMPERATURE_FAN=chamber_fan" in cmd:
            self.chamber["target"] = float(cmd.split("TARGET=")[1])
        if cmd == "TURN_OFF_HEATERS":
            self.bed["target"] = 0

    def test_goal_reached_cycles_fans_restores_before_return(self):
        def heat(now):
            self.chamber["temperature"] = 30 + now * 2
            self.bed["temperature"] = 95 if now < 6 else 82
            return self.pause(now)
        self.reactor.pause.side_effect = heat
        self.settings["bed_assist_degrees_above_commanded"] = 50
        self.assist.cmd_warmup(self.gcmd)
        self.assertEqual(self.clock, 6)
        self.assertIn("M106 S38", self.sent)
        self.assertIn("M106 P2 S255", self.sent)
        self.assertIn("SET_HEATER_TEMPERATURE HEATER=heater_bed TARGET=100.0", self.sent)
        self.assertEqual(self.bed["target"], 80)
        self.assertEqual(self.chamber["target"], 35)
        self.assertEqual(self.sent[-1], "M106 P2 S0")
        self.assertEqual([call.args[0][2] for call in self.moves.call_args_list], [195, 30])
        self.assertNotIn("chamber_heater", " ".join(self.sent))

    def test_circulation_only_never_boosts_bed(self):
        self.settings["bed_assist_bed_target"] = 80
        self.assist.cmd_warmup(self.gcmd)
        self.assertIn("M106 P2 S38", self.sent)
        self.assertEqual([cmd for cmd in self.sent if "HEATER=heater_bed" in cmd],
                         ["SET_HEATER_TEMPERATURE HEATER=heater_bed TARGET=80"])
        self.assertEqual(self.chamber["target"], 35)
        self.assertEqual(self.moves.call_count, 2)

    def test_sensor_failure_during_boost_stops_heat_and_fans(self):
        def lose_sensor(now):
            self.chamber["temperature"] = float("nan")
            return self.pause(now)
        self.reactor.pause.side_effect = lose_sensor
        with self.assertRaisesRegex(RuntimeError, "temperature unavailable"):
            self.assist.cmd_warmup(self.gcmd)
        self.assertEqual(self.bed["target"], 0)
        self.assertEqual(self.chamber["target"], 35)
        self.assertEqual(self.sent[-3:-1], ["M106 S0", "M106 P2 S0"])
        self.assertEqual(self.moves.call_count, 1)

    def test_unreachable_goal_times_out_and_restores(self):
        self.assist.cmd_warmup(self.gcmd)
        self.assertEqual(self.clock, 6)
        self.assertEqual(self.bed["target"], 80)
        self.assertEqual(self.chamber["target"], 35)
        self.assertIn("timed out", self.gcmd.respond_info.call_args.args[0])

    def test_cancel_never_reheats_or_returns_z(self):
        self.stop.is_cancel_pending.side_effect = lambda: self.clock >= 1
        with self.assertRaisesRegex(RuntimeError, "cancelled"):
            self.assist.cmd_warmup(self.gcmd)
        self.assertEqual(self.bed["target"], 0)
        self.assertEqual(self.chamber["target"], 35)
        self.assertEqual(self.moves.call_count, 1)
        self.assertEqual(self.sent[-3:-1], ["M106 S0", "M106 P2 S0"])

    def test_bed_not_settled_aborts_before_probing(self):
        self.bed["temperature"] = 97
        with self.assertRaisesRegex(RuntimeError, "before probing"):
            self.assist.cmd_warmup(self.gcmd)
        self.assertEqual(self.bed["target"], 0)
        self.assertEqual(self.clock, 11)

    def test_disabled_already_warm_or_zero_goal_skips(self):
        for key in ("bed_assist_enabled", "standard_chamber_target"):
            with patch.dict(self.settings, {key: 0}):
                self.assist.cmd_warmup(self.gcmd)
        self.chamber["temperature"] = 35
        self.assist.cmd_warmup(self.gcmd)
        self.assertFalse(self.sent)
        self.moves.assert_not_called()

    def test_rejects_incompatible_or_unhomed_setup_and_invalid_settings(self):
        for key, value in (("cartographer", object()), ("k2_start_print_fast_stop", None),
                           ("gcode_macro _K2_PRO_STOCK_START_PRINT", None)):
            with patch.dict(self.objects, {key: value}), self.assertRaises(RuntimeError):
                self.assist.cmd_warmup(self.gcmd)
        for key, value in (("bed_restore_z_height", 271), ("standard_chamber_target", 41),
                           ("bed_assist_z_height", float("nan"))):
            with patch.dict(self.settings, {key: value}), self.assertRaises(RuntimeError):
                self.assist.cmd_warmup(self.gcmd)
        self.objects["toolhead"].get_status.return_value["homed_axes"] = "xy"
        with self.assertRaises(RuntimeError):
            self.assist.cmd_warmup(self.gcmd)
        self.assertFalse(self.sent)
        self.moves.assert_not_called()
