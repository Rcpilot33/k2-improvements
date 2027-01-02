#!/usr/bin/env python3

import configparser
import importlib.util
import os
import shutil
import subprocess
import sys
import tempfile
import types
import unittest
from unittest.mock import Mock, patch
from pathlib import Path


MODULE_PATH = Path(__file__).with_name("screws_tilt_adjust.py")
PACKAGE = "screws_tilt_adjust_test_package"
sys.modules.setdefault(PACKAGE, types.ModuleType(PACKAGE))
sys.modules.setdefault(PACKAGE + ".probe", types.ModuleType(PACKAGE + ".probe"))
SPEC = importlib.util.spec_from_file_location(
    PACKAGE + ".screws_tilt_adjust", MODULE_PATH)
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)
BASH = shutil.which("bash") or "C:/Program Files/Git/bin/bash.exe"


@unittest.skipUnless(Path(BASH).is_file(), "bash required")
class StandardInstallTests(unittest.TestCase):
    def test_fresh_upgrade_repeat_and_custom_profile(self):
        profile = MODULE_PATH.with_name("screws_tilt_adjust_standard.cfg").read_bytes()
        v2 = (profile.replace(b"12,", b"17,").replace(b"247,", b"248,")
              .replace(b", 50", b", 49").replace(b", 215", b", 219"))
        v1 = (b"# F021 provisional sampling points. Verify against the physical bed screws.\n"
              + v2.split(b"\n", 1)[1].replace(b"17,", b"30,").replace(b"248,", b"230,")
              .replace(b", 49", b", 30").replace(b", 219", b", 230"))
        custom = v2.replace(b"speed: 150", b"speed: 100")
        # Stop at the config link, before any printer helpers or restarts.
        script = """
        HOME="$FIXTURE"
        get_sn_mac.sh() { echo F021; }
        ln() {
            echo "$2"
            case "$3" in *.cfg) cat "$2" > "$3"; exit 0 ;; esac
        }
        . "$0"
        """
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "printer_data/config/custom/screws_tilt_adjust.cfg"
            target.parent.mkdir(parents=True)
            for case, previous in (("fresh", None), ("upgrade v1", v1), ("upgrade v2", v2),
                                   ("repeat", profile), ("custom", custom)):
                with self.subTest(case=case):
                    if previous is not None:
                        target.write_bytes(previous)
                    result = subprocess.run(
                        [BASH, "-c", script, MODULE_PATH.with_name("install.sh").as_posix()],
                        env=dict(os.environ, FIXTURE=Path(directory).as_posix()),
                        capture_output=True, text=True, timeout=10)
                    if case == "custom":
                        self.assertEqual(result.returncode, 1, result.stderr)
                        self.assertIn("Preserved custom", result.stderr)
                        self.assertEqual(result.stdout, "")
                        self.assertEqual(target.read_bytes(), custom)
                    else:
                        self.assertEqual(result.returncode, 0, result.stderr)
                        self.assertEqual(target.read_bytes(), profile)


class BedDropTests(unittest.TestCase):
    def make_adjuster(self, distance=None):
        config = Mock()
        config.get.side_effect = lambda key, default=None: (
            '10, 10' if key in ('screw1', 'screw2', 'screw3') else default)
        config.getfloatlist.return_value = (10., 10.)
        config.getchoice.return_value = 0
        config.error = ValueError
        config.getfloat.side_effect = lambda key, default, **kwargs: (
            default if distance is None else distance)
        with patch.object(MODULE.probe, 'ProbePointsHelper', create=True):
            adjuster = MODULE.ScrewsTiltAdjust(config)
        config.getfloat.assert_called_once_with('bed_drop_distance', 200., minval=0.)
        return adjuster

    def test_default_and_configured_drop_reach_the_motion_command(self):
        for distance, current, maximum, target in (
                (None, 10., 350., 210.), (75., 10., 350., 85.),
                (1000., 10., 350., 349.5), (100., 290., 300., 299.5)):
            with self.subTest(distance=distance, current=current):
                adjuster = self.make_adjuster(distance)
                toolhead = Mock()
                toolhead.get_status.return_value = {'axis_maximum': [350., 350., maximum]}
                toolhead.get_position.return_value = [50., 50., current, 0.]
                adjuster.printer.lookup_object.return_value = toolhead
                adjuster._lower_bed_for_adjustment(Mock())
                toolhead.manual_move.assert_called_once_with([None, None, target], 20.)
                toolhead.wait_moves.assert_called_once_with()

    def test_disabled_or_at_limit_never_moves_the_bed_up(self):
        for distance, current in ((0., 10.), (200., 349.5), (200., 350.)):
            adjuster = self.make_adjuster(distance)
            toolhead = Mock()
            toolhead.get_status.return_value = {'axis_maximum': [350., 350., 350.]}
            toolhead.get_position.return_value = [50., 50., current, 0.]
            adjuster.printer.lookup_object.return_value = toolhead
            adjuster._lower_bed_for_adjustment(Mock())
            toolhead.manual_move.assert_not_called()
            toolhead.wait_moves.assert_not_called()

    def test_nonfinite_setting_is_rejected(self):
        for distance in (float('nan'), float('inf'), -float('inf')):
            with self.assertRaisesRegex(ValueError, 'must be finite'):
                self.make_adjuster(distance)

    def test_failed_probing_does_not_drop_bed(self):
        adjuster = self.make_adjuster(75.)
        adjuster._prepare_safe_probe_points = Mock()
        adjuster._lower_bed_for_adjustment = Mock()
        adjuster.probe_helper.start_probe.side_effect = RuntimeError('probe failed')
        gcmd = Mock()
        gcmd.get.return_value = None
        with self.assertRaisesRegex(RuntimeError, 'probe failed'):
            adjuster.cmd_SCREWS_TILT_CALCULATE(gcmd)
        adjuster._lower_bed_for_adjustment.assert_not_called()


class SafeProbeCoordinateTests(unittest.TestCase):
    def test_standard_screw_centers_in_probing_order(self):
        profile = configparser.ConfigParser(interpolation=None)
        profile.read(MODULE_PATH.with_name("screws_tilt_adjust_standard.cfg"))
        macro = profile["gcode_macro SCREWS_TILT_CALCULATE"]["gcode"]
        self.assertNotIn("Z_TILT_ADJUST", macro)
        self.assertLess(macro.index("G28"), macro.index("_OG_SCREWS_TILT_CALCULATE"))
        screws = profile["screws_tilt_adjust"]
        for index, (name, x, y) in enumerate((
                ("Front Left", 12, 50), ("Front Right", 247, 50),
                ("Rear Right", 247, 215), ("Rear Left", 12, 215)), 1):
            key = f"screw{index}"
            self.assertEqual(screws[key + "_name"], name)
            point = tuple(map(float, screws[key].split(",")))
            self.assertEqual(point, (x, y))
            self.assertEqual(MODULE.calculate_safe_probe_coordinate(
                point[0], 0., 260., 0.), x)
            for offset in (0., -15., 36.):
                self.assertEqual(MODULE.calculate_safe_probe_coordinate(
                    point[1], 0., 260., offset), y)

    def test_stock_probe_keeps_screw_coordinate(self):
        self.assertEqual(
            MODULE.calculate_safe_probe_coordinate(28., 0., 352., 0.),
            28.)

    def test_stranula_offset_keeps_reachable_physical_screw_coordinate(self):
        probe_y = MODULE.calculate_safe_probe_coordinate(
            28., 0., 352., -15.)
        self.assertEqual(probe_y, 28.)
        self.assertEqual(probe_y - (-15.), 43.)

    def test_jimmyv_offset_uses_closest_safe_front_point(self):
        probe_y = MODULE.calculate_safe_probe_coordinate(
            28., 0., 352., 36.)
        self.assertEqual(probe_y, 36.5)
        self.assertEqual(probe_y - 36., .5)

    def test_negative_offset_trims_rear_probe_boundary(self):
        self.assertEqual(
            MODULE.calculate_safe_probe_coordinate(351., 0., 352., -15.),
            336.5)

    def test_impossible_probe_range_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "no reachable range"):
            MODULE.calculate_safe_probe_coordinate(28., 0., 20., 25.)

    def test_bed_access_move_uses_requested_distance(self):
        self.assertEqual(MODULE.calculate_bed_access_z(10., 350.), 210.)

    def test_bed_access_move_stays_inside_z_maximum(self):
        self.assertEqual(MODULE.calculate_bed_access_z(200., 350.), 349.5)


if __name__ == "__main__":
    unittest.main()
