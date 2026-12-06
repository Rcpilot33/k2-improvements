import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, NonCallableMock, call, patch

import camera
import fluidd_camera
import k2_nozzle_video as video


class VideoModeTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        (root / "custom").mkdir()
        self.config = Mock()
        printer = self.config.get_printer()
        printer.get_start_args.return_value = {"config_file": str(root / "printer.cfg")}
        self.stats = NonCallableMock()
        self.stats.get_status.return_value = {"state": "standby"}
        printer.lookup_object.side_effect = {"print_stats": self.stats, "gcode": Mock()}.get
        self.module = video.load_config(self.config)
        self.module.ready()
        spawn = patch.object(video.subprocess, "Popen")
        self.spawn = spawn.start()
        self.addCleanup(spawn.stop)
        self.worker = self.spawn.return_value
        self.worker.poll.return_value = None
        self.worker.kill.side_effect = lambda: setattr(self.worker.poll, "return_value", -9)

    def command(self, action, mode=None):
        params = {"ACTION": action}
        if mode is not None:
            params["MODE"] = mode
        gcmd = Mock()
        gcmd.get.side_effect = params.get
        gcmd.error.side_effect = ValueError
        self.module.command(gcmd)
        return gcmd.respond_info.call_args.args[0]

    def test_klipper_can_sample_system_stats_with_video_loaded(self):
        system = Mock(spec=["stats"])
        system.stats.return_value = (False, "sysload=1.53")
        # Match the K2 statistics_ext collector's Ready-time callback discovery.
        callbacks = [obj.stats for obj in (self.module, system) if hasattr(obj, "stats")]
        for eventtime in (3., 6.):
            self.assertEqual([cb(eventtime) for cb in callbacks], [(False, "sysload=1.53")])
        self.assertEqual(system.stats.call_args_list, [call(3.), call(6.)])

    def test_manual_is_default_and_buttons_ignore_print_transitions(self):
        self.stats.get_status.return_value = {"state": "printing"}
        self.module._tick(1)
        self.spawn.assert_not_called()
        self.command("start")
        self.module._tick(2)
        self.command("start")
        self.stats.get_status.return_value = {"state": "complete"}
        self.module._tick(3)
        self.spawn.assert_called_once()
        self.assertIn("MANUAL mode, stream process running", self.command("status"))
        self.command("stop")
        self.module._tick(4)
        self.module._tick(5)
        self.worker.kill.assert_called_once()
        self.assertFalse(self.module.get_status(5)["running"])

    def test_auto_starts_on_print_and_keeps_worker_through_pause(self):
        self.command("mode")
        self.module._tick(1)
        self.spawn.assert_not_called()
        for now, state in enumerate(("printing", "paused", "printing"), start=2):
            self.stats.get_status.return_value = {"state": state}
            self.module._tick(now)
            self.assertTrue(self.module.get_status(now)["running"])
        self.spawn.assert_called_once()
        self.assertIn("Select Manual", self.command("stop"))
        for now, state in enumerate(("complete", "cancelled", "error", "standby"), start=5):
            with self.subTest(state=state):
                self.stats.get_status.return_value = {"state": state}
                self.module._tick(now)
                self.module._tick(now + 1)
                self.assertFalse(self.module.get_status(now)["running"])
                self.worker.poll.return_value = None
                self.stats.get_status.return_value = {"state": "printing"}
                self.module._tick(now + 2)
        self.assertEqual(self.worker.kill.call_count, 4)

    def test_switching_modes_and_remembering_selection(self):
        self.stats.get_status.return_value = {"state": "printing"}
        self.command("mode", "auto")
        self.module._tick(1)
        self.assertEqual(video.load_config(self.config).mode, "auto")
        self.command("mode")
        self.stats.get_status.return_value = {"state": "complete"}
        self.module._tick(2)
        self.worker.kill.assert_not_called()
        fresh = video.load_config(self.config)
        self.assertEqual(fresh.mode, "manual")
        self.assertFalse(fresh.manual_on)
        self.command("mode", "auto")
        self.module._tick(3)
        self.worker.kill.assert_called_once()

    def test_worker_exit_retries_only_while_wanted(self):
        self.command("start")
        self.module._tick(10)
        self.worker.poll.return_value = 1
        self.module._tick(11)
        self.module._tick(15)
        self.spawn.assert_called_once()
        self.module._tick(16)
        self.assertEqual(self.spawn.call_count, 2)
        self.command("stop")
        self.module._tick(50)
        self.assertEqual(self.spawn.call_count, 2)

    def test_shutdown_kills_only_the_managed_worker(self):
        self.command("start")
        self.module._tick(1)
        self.module.close()
        self.module.close()
        self.worker.kill.assert_called_once()
        self.module.reactor.update_timer.assert_called_with(self.module.timer, self.module.reactor.NEVER)

    def test_worker_streams_from_the_identified_camera(self):
        with patch.object(camera.shutil, "which", return_value="/usr/bin/ffmpeg"), \
             patch.object(camera, "camera_node", return_value=Path("video7")), \
             patch.object(camera.os, "execv") as execute:
            camera.run(["stream"])
            binary, argv = execute.call_args.args
            self.assertEqual(binary, "/usr/bin/ffmpeg")
            self.assertEqual(argv[argv.index("-i") + 1], "/dev/video7")
            self.assertEqual(argv[argv.index("-headers") + 1], "Access-Control-Allow-Origin: *\r\n")
            self.assertEqual(argv[-1], "http://0.0.0.0:8082/")


class FluiddWebcamTests(unittest.TestCase):
    def test_add_remove_and_repeated_requests_preserve_other_cameras(self):
        front = {"name": "Front", "uid": "front", "source": "config"}
        cameras = [front]

        def moonraker(path, method="GET", body=None):
            if method == "POST":
                cameras.append(dict(body, uid="3do", source="database"))
            elif method == "DELETE":
                self.assertEqual(path, "item?uid=3do")
                cameras.pop()
            return {"webcams": cameras}

        with patch.object(fluidd_camera, "request", side_effect=moonraker) as request, \
             patch.object(fluidd_camera, "get_ip_address", return_value="192.168.1.10"):
            fluidd_camera.configure("add")
            fluidd_camera.configure("add")
            self.assertEqual(len(cameras), 2)
            self.assertEqual(cameras[1]["stream_url"], "http://192.168.1.10:8082/")
            self.assertEqual(cameras[1]["service"], "mjpegstreamer")
            fluidd_camera.configure("remove")
            fluidd_camera.configure("remove")
            self.assertEqual(cameras, [front])
            self.assertEqual(request.call_args_list.count(call("item?uid=3do", "DELETE")), 1)

    def test_preserve_a_manually_created_same_name_entry(self):
        cameras = [{"name": fluidd_camera.NAME, "uid": "user", "source": "database"}]
        with patch.object(fluidd_camera, "request", return_value={"webcams": cameras}) as request, \
             patch.object(fluidd_camera, "get_ip_address", return_value="192.168.1.10"):
            with self.assertRaisesRegex(ValueError, "already uses"):
                fluidd_camera.configure("add")
            fluidd_camera.configure("remove")
            self.assertEqual(request.call_args_list, [call("list"), call("list")])
