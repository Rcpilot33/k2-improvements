"""Offline tests for stock-probe mode selection, calibration and upgrades."""
import hashlib
import importlib.util
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import configure
import k2_prtouch_mesh as mesh


def grid(edge=345, count=19):
    return dict(mesh_min=(5, 5), mesh_max=(edge, edge),
                x_count=count, y_count=count, algo="bicubic")


class PrintMeshTests(unittest.TestCase):
    def test_limits_density_and_combined_first_layer(self):
        for edge, count in ((345, 19), (295, 13), (255, 11), (255, 19)):
            config = grid(edge, count)
            plan, reason = mesh.plan_mesh(config, [
                [(3, 30), (20, 30), (20, 40)],
                [(edge - 15, 25), (edge, 25), (edge, 35)]], 5)
            self.assertIsNone(reason)
            self.assertEqual(plan, ([5, 20], [edge, 45], [count, count]))
            small, _ = mesh.plan_mesh(config, [[(30, 20), (40, 20), (40, 31)]], 5)
            self.assertEqual(small, ([25, 15], [45, 36], [5, 5]))

    def test_spiral_rounds_up_and_expands_thin_strips_inside_the_bed(self):
        for y, end in ((5, 10), (340, 345)):
            (low, high, counts), _ = mesh.plan_mesh(
                grid(), [[(5, y), (345, y), (345, end)]], 0)
            self.assertEqual(counts, [19, 19])
            self.assertEqual(high[1] - low[1], 18)
            self.assertTrue(5 <= low[1] <= y < end <= high[1] <= 345)
        plan, _ = mesh.plan_mesh(grid(), [[(30, 20), (115, 20), (115, 40)]], 0)
        self.assertEqual(plan[2], [7, 7])
        for config in (grid(count=8), dict(grid(), y_count=17)):
            with self.assertRaisesRegex(ValueError, "spiral"):
                mesh.plan_mesh(config, [], 5)

    def test_missing_or_unusable_bounds_use_full_grid(self):
        for polygons in ([], [None], [[(1, 2)]], [[(1, 5)] * 3],
                         [[(10, 12), (40, float("nan")), (30, 50)]]):
            plan, reason = mesh.plan_mesh(grid(), polygons, 5)
            self.assertTrue(reason)
            self.assertEqual(plan, ((5, 5), (345, 345), (19, 19)))

    def setUp(self):
        self.bed = Mock()
        self.bed.set_mesh.side_effect = lambda value: setattr(self.bed, "z_mesh", value)
        self.bed.get_mesh.side_effect = lambda: self.bed.z_mesh
        self.bed.bmc = SimpleNamespace(
            orig_config=grid(), mesh_config=grid(), bedmesh=self.bed,
            substituted_indices={}, probe_helper=SimpleNamespace(points=["original"]))
        self.gcode = Mock(error=ValueError)
        self.config = Mock()
        self.config.getsection.return_value.getintlist.return_value = (19, 19)
        self.native = SimpleNamespace(phelper=self.bed.bmc.probe_helper,
                                      config=self.config, lst_mesh=["previous"])
        self.objects = {
            "prtouch_v3": self.native,
            "gcode": self.gcode, "bed_mesh": self.bed,
            "probe": SimpleNamespace(name="prtouch_v3"),
            "print_stats": Mock(), "prime_tower": Mock(), "toolhead": Mock()}
        self.objects["prime_tower"].wait_for_scan.return_value = {}
        self.objects["toolhead"].get_status.return_value = {"homed_axes": "xyz"}
        self.stats = self.objects["print_stats"].get_status
        self.stats.return_value = {"state": "standby"}
        printer = Mock()
        printer.lookup_object = self.objects.get
        self.cmd = Mock(error=ValueError)
        self.cmd.get_float.return_value = 5
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name, "mode.json")
        target = patch.object(mesh, "MODE_FILE", self.path)
        target.start()
        self.addCleanup(target.stop)
        self.plugin = mesh.PRTouchMesh(SimpleNamespace(get_printer=lambda: printer))

    def test_full_fallback_and_crop_never_save_a_profile(self):
        original_save = self.bed.save_profile
        for cropped in (False, True):
            if cropped:
                self.objects["prime_tower"].wait_for_scan.return_value = dict(
                    detected=True, polygon=[(20, 20), (30, 20), (30, 30)])
            result = Mock()
            size = 5 if cropped else 19
            result.get_probed_matrix.return_value = [[0.] * size] * size

            def calibrate(script):
                self.assertTrue(script.startswith("BED_MESH_CALIBRATE "))
                self.assertIn("PROBE_COUNT=%d,%d" % (size, size), script)
                cal = self.bed.bmc
                cal.probe_helper.points = []
                cal.mesh_config["x_count"] = size
                cal.bedmesh.set_mesh(result)
                cal.bedmesh.save_profile("default")
                # Compiled PR Touch multi_probe_end repeats the save on
                # the real bed, bypassing the calibrator's temporary view.
                self.bed.save_profile("default")

            self.gcode.run_script_from_command.side_effect = calibrate
            self.plugin.cmd_mesh(self.cmd)
            self.assertIs(self.plugin.active, result)
            self.bed.set_mesh.assert_called_with(result)
            self.assertIs(self.bed.save_profile, original_save)
            self.bed.save_profile.assert_not_called()
            self.assertEqual(self.bed.pmgr.current_profile, "")
            self.assertEqual(self.bed.bmc.mesh_config, grid())
            self.assertEqual(self.bed.bmc.probe_helper.points, ["original"])
            self.assertIs(self.bed.bmc.bedmesh, self.bed)
            if not cropped:
                self.assertIn("full bed", self.cmd.respond_info.call_args_list[0].args[0])
        self.bed.bmc.bedmesh.save_profile("manual")
        self.bed.save_profile.assert_called_once_with("manual")

    def test_native_spiral_reads_the_cropped_count_and_sees_the_final_mesh(self):
        self.objects["prime_tower"].wait_for_scan.return_value = dict(
            detected=True, polygon=[(112.4, 112.4), (237.6, 112.4), (237.6, 237.6)])
        self.cmd.get_float.return_value = 11.5
        result = Mock()
        result.get_probed_matrix.return_value = [[0.] * 9 for _ in range(9)]

        def calibrate(script):
            self.assertIn("PROBE_COUNT=9,9", script)
            # 1.1.8.0 constructs its spiral from the config independently
            # of the generated points, indexing the center before sample 1.
            cfg = self.native.config
            x, y = cfg.getsection("bed_mesh").getintlist("probe_count", (3, 3))
            self.assertEqual(list(range(81))[(x * y) // 2], 40)
            self.assertIs(cfg.getsection("printer"), self.config.getsection("printer"))
            self.assertEqual(self.native.lst_mesh, [])
            self.bed.bmc.bedmesh.set_mesh(result)
            self.bed.bmc.bedmesh.save_profile("default")
            self.assertIs(self.bed.get_mesh(), result)
            self.native.lst_mesh = result.get_probed_matrix()

        self.gcode.run_script_from_command.side_effect = calibrate
        self.plugin.cmd_mesh(self.cmd)
        self.assertIs(self.native.config, self.config)
        self.assertEqual(self.native.config.getsection("bed_mesh").getintlist("probe_count"), (19, 19))
        self.assertEqual(self.native.lst_mesh, ["previous"])
        self.bed.save_profile.assert_not_called()
        self.assertEqual(self.plugin.get_status(0)["grid_version"], 3)

    def test_real_first_layer_scan_expands_slicer_bounds_for_brim_and_tower(self):
        spec = importlib.util.spec_from_file_location(
            "prime_tower", configure.ROOT / "features/prime_tower/prime_tower.py")
        scanner = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(scanner)
        path = Path(self.tmp.name, "footprint.gcode")
        path.write_text("""G90
M83
G1 X1 Y1
G1 X5 Y5 E1
;LAYER_CHANGE
;TYPE:Brim
G1 X50 Y60
G1 X70 Y80 E1
;TYPE:Prime tower
G1 X200 Y210
G1 X220 Y230 E1
;LAYER_CHANGE
G1 X340 Y340 E1
; enable_prime_tower = 1
; wipe_tower_no_sparse_layers = 0
""")
        self.objects["prime_tower"].wait_for_scan.return_value = scanner.parse_prime_tower(path)
        objects = self.objects["exclude_object"] = Mock()
        objects.get_status.return_value = {"objects": [
            {"polygon": [[70, 40], [100, 40], [100, 80]]}]}
        self.cmd.get_float.return_value = 11.5
        with patch.object(mesh, "probe_mesh") as probe:
            self.plugin.cmd_mesh(self.cmd)
        low, high, counts = probe.call_args.args[2]
        self.assertEqual(low, [38, 28.5])
        self.assertEqual(high, [232, 242])
        self.assertEqual(counts, [13, 13])

    def test_incompatible_helper_and_invalid_results_never_publish_a_mesh(self):
        self.native.phelper = None
        with self.assertRaisesRegex(ValueError, "Unsupported"):
            self.plugin.cmd_mesh(self.cmd)
        self.gcode.run_script_from_command.assert_not_called()
        self.native.phelper = self.bed.bmc.probe_helper
        result = Mock()
        result.get_probed_matrix.return_value = [[1.]]
        self.gcode.run_script_from_command.side_effect = lambda _: self.bed.bmc.bedmesh.set_mesh(result)
        with self.assertRaisesRegex(ValueError, "unexpected mesh size"):
            self.plugin.cmd_mesh(self.cmd)
        self.bed.set_mesh.assert_called_once_with(None)
        self.assertIs(self.native.config, self.config)

    def test_cancel_restores_native_state_and_never_publishes_partial_result(self):
        original_save = self.bed.save_profile
        def cancel(script):
            result = Mock()
            result.get_probed_matrix.return_value = [[0.] * 19 for _ in range(19)]
            self.bed.bmc.bedmesh.set_mesh(result)
            self.bed.save_profile("default")
            self.bed.bmc.probe_helper.points = []
            raise RuntimeError("cancel")

        self.gcode.run_script_from_command.side_effect = cancel
        with self.assertRaisesRegex(RuntimeError, "cancel"):
            self.plugin.cmd_mesh(self.cmd)
        self.assertIsNone(self.bed.get_mesh())
        self.assertIs(self.bed.save_profile, original_save)
        self.assertIs(self.native.config, self.config)
        self.assertEqual(self.native.lst_mesh, ["previous"])
        self.bed.save_profile.assert_not_called()
        self.assertIs(self.bed.bmc.bedmesh, self.bed)
        self.assertEqual(self.bed.bmc.probe_helper.points, ["original"])
        self.assertIsNone(self.plugin.active)

    def test_blocked_tower_or_cartographer_prevents_probing(self):
        self.objects["prime_tower"].wait_for_scan.return_value = dict(
            blocked=True, block_reason="delayed tower")
        with self.assertRaisesRegex(ValueError, "delayed tower"):
            self.plugin.cmd_mesh(self.cmd)
        self.objects["cartographer"] = object()
        with self.assertRaisesRegex(ValueError, "stock PR Touch"):
            self.plugin.cmd_mesh(self.cmd)
        self.gcode.run_script_from_command.assert_not_called()

    def test_slicer_polygons_without_scan_and_incomplete_calibration(self):
        objects = Mock()
        objects.get_status.return_value = {"objects": [
            {"polygon": [[25, 40], [35, 40], [35, 50]]}]}
        self.objects["exclude_object"] = objects
        with self.assertRaisesRegex(ValueError, "did not complete"):
            self.plugin.cmd_mesh(self.cmd)
        script = self.gcode.run_script_from_command.call_args.args[0]
        self.assertIn("MESH_MIN=20,35 MESH_MAX=40,55", script)
        self.bed.save_profile.assert_not_called()
        self.assertIs(self.bed.bmc.bedmesh, self.bed)

    def test_mode_changes_only_between_prints(self):
        self.assertTrue(self.plugin.get_status(0)["adaptive"])
        self.cmd.get.return_value = "saved"
        for state in ("paused", "printing"):
            self.stats.return_value = {"state": state}
            with self.assertRaises(ValueError):
                self.plugin.cmd_mode(self.cmd)
        self.assertFalse(self.path.exists())
        self.stats.return_value = {"state": "complete"}
        self.plugin.cmd_mode(self.cmd)
        self.assertEqual(mesh.read_mode(self.path), "SAVED")
        self.assertFalse(self.plugin.get_status(0)["adaptive"])
        self.cmd.get.return_value = "adaptive"
        self.plugin.cmd_mode(self.cmd)
        self.assertEqual(mesh.read_mode(self.path), "ADAPTIVE")

    def test_cleanup_preserves_pause_and_replacement_mesh(self):
        self.plugin.active = self.bed.z_mesh = object()
        self.stats.return_value = {"state": "paused"}
        self.plugin._clear_finished()
        self.bed.set_mesh.assert_not_called()
        self.stats.return_value = {"state": "complete"}
        self.plugin._clear_finished()
        self.bed.set_mesh.assert_called_once_with(None)
        self.plugin.active = object()
        self.plugin._clear_finished()
        self.bed.set_mesh.assert_called_once_with(None)


class InstallerTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.custom = self.root / "custom"
        self.custom.mkdir()
        self.main = self.custom / "main.cfg"
        self.main.write_text("[include start_print.cfg]\n[include start_print_pro.cfg]\n")
        for name in ("start_print.cfg", "start_print_pro.cfg"):
            (self.custom / name).write_text("_PRTOUCH_ADAPTIVE_MESH")
        (self.root / "printer.cfg").write_text("[prtouch_v3]\n")
        self.extras = self.root / "klippy/extras"
        self.extras.mkdir(parents=True)
        for name in configure.STOCK:
            (self.extras / name).write_bytes(b"stock")
        hashes = patch.dict(configure.STOCK, dict.fromkeys(
            configure.STOCK, hashlib.sha256(b"stock").hexdigest()))
        hashes.start()
        self.addCleanup(hashes.stop)
        self.status = {"print_stats": {"state": "standby"},
                       "configfile": {"config": {"prtouch_v3": {}}}}

    def test_standard_rejects_mismatched_grid_then_installs_and_repairs(self):
        bed = {"mesh_min": [5, 5], "mesh_max": [255, 255], "probe_count": [19, 19]}
        settings = self.status["configfile"]["settings"] = {"bed_mesh": bed}
        for default in ({}, {"x_count": 11, "y_count": 11}, {"x_count": 19, "y_count": 11}):
            settings["bed_mesh default"] = default
            with self.assertRaisesRegex(ValueError, "19x19 default"):
                configure.configure("F021", self.root, self.root, self.status)
        settings["bed_mesh default"] = {"x_count": 19, "y_count": 19}
        for invalid in (dict(mesh_max=[345, 345]), dict(mesh_min=[5, 0]), dict(probe_count=[18, 18])):
            with patch.dict(bed, invalid), self.assertRaises(ValueError):
                configure.configure("F021", self.root, self.root, self.status)
        self.assertFalse((self.custom / "prime_tower.cfg").exists())
        self.assertNotIn("prtouch_adaptive_mesh", self.main.read_text())
        configure.configure("F021", self.root, self.root, self.status)
        mode = self.custom / "prtouch_mesh_mode.json"
        self.assertEqual(mesh.read_mode(mode), "ADAPTIVE")
        mesh.write_mode(mode, "SAVED")
        for status in (self.status, None):
            configure.configure("F021", self.root, self.root, status)
            self.assertEqual(mesh.read_mode(mode), "SAVED")
            self.assertEqual(self.main.read_text().count("[include prtouch_adaptive_mesh.cfg]"), 1)

    def test_fresh_then_repair_and_ota_preserve_settings(self):
        for model in ("F008", "F012"):
            configure.configure(model, self.root, self.root, self.status)
            scanner = self.custom / "prime_tower.cfg"
            mode = self.custom / "prtouch_mesh_mode.json"
            scanner.write_text("[prime_tower]\n# customized\n")
            mesh.write_mode(mode, "SAVED")
            helper = self.extras / "k2_prtouch_mesh.py"
            helper.unlink()
            configure.configure(model, self.root, self.root, None)
            self.assertTrue(helper.is_file())
            self.assertEqual(mesh.read_mode(mode), "SAVED")
            self.assertIn("# customized", scanner.read_text())
            self.assertEqual(self.main.read_text().count("[include prtouch_adaptive_mesh.cfg]"), 1)
            self.assertEqual(self.main.read_text().count("[include prime_tower.cfg]"), 1)
            self.assertNotIn("kamp", self.main.read_text().lower())

    def test_rejects_busy_incompatible_or_unverified_without_writes(self):
        for model, state, settings in (("F000", "standby", {"prtouch_v3": {}}),
                                       ("F012", "printing", {"prtouch_v3": {}}),
                                       ("F021", "paused", {"prtouch_v3": {}}),
                                       ("F021", "standby", {"cartographer": {}}),
                                       ("F008", "standby", {"cartographer": {}})):
            with self.assertRaises(ValueError):
                configure.configure(model, self.root, self.root,
                                    {"print_stats": {"state": state},
                                     "configfile": {"config": settings}})
        for name in ("probe.py", "prtouch_v3_wrapper.cpython-39.so"):
            (self.extras / name).write_bytes(b"custom")
            with self.assertRaisesRegex(ValueError, "Unverified"):
                configure.configure("F008", self.root, self.root, None)
            (self.extras / name).write_bytes(b"stock")
        self.assertFalse((self.custom / "prime_tower.cfg").exists())
        self.assertNotIn("prtouch_adaptive_mesh", self.main.read_text())
