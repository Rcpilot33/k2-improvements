import tempfile
from pathlib import Path
import unittest
from unittest.mock import Mock, call, patch

import camera
import configure_fluidd_layout as layout


class CameraTests(unittest.TestCase):
    def test_select_only_the_matching_capture_node(self):
        with tempfile.TemporaryDirectory() as root:
            entries = []
            for number, vendor, product, index in [
                (0, "1d6c", "0103", "0"), (4, "1bcf", "0b31", "0"),
                (5, "1bcf", "0b31", "1"), (6, "1bcf", "ffff", "0"),
            ]:
                device = Path(root) / str(number)
                entry = device / "video4linux" / ("video%d" % number)
                entry.mkdir(parents=True)
                for file, value in [(entry / "index", index), (device / "idVendor", vendor),
                                    (device / "idProduct", product)]:
                    file.write_text(value + "\n")
                entries.append(entry)
            video_class = Mock()
            video_class.glob.return_value = entries
            self.assertEqual(camera.camera_node(video_class).name, "video4")
            video_class.glob.return_value = entries[:1]
            with self.assertRaisesRegex(ValueError, "found 0"):
                camera.camera_node(video_class)
            video_class.glob.return_value = entries + [entries[1]]
            with self.assertRaisesRegex(ValueError, "found 2"):
                camera.camera_node(video_class)

    def test_manual_and_auto_modes(self):
        for action, (mode, auto, manual) in camera.AUTO.items():
            control, low, _ = camera.CONTROLS[action]
            self.assertEqual(camera.settings(action, "auto"), [(mode, auto)])
            self.assertEqual(camera.settings(action, str(low)), [(mode, manual), (control, low)])

    def test_ranges_validated_before_usb_access(self):
        with patch.object(camera, "camera_node", side_effect=AssertionError):
            for action, (_, low, high) in camera.CONTROLS.items():
                for invalid in (str(low - 1), str(high + 1), "12.3", ""):
                    with self.assertRaises(ValueError):
                        camera.run([action, invalid])

    def test_led_modes(self):
        for value, expected in [("off", 0), ("stream", 1), ("on", 2)]:
            self.assertEqual(camera.settings("light", value), [("backlight_compensation", expected)])

    def test_manual_focus_sends_mode_before_value_to_the_selected_device(self):
        with tempfile.TemporaryDirectory() as root:
            entry = Path(root) / "video7"
            entry.touch()
            with patch.object(camera, "camera_node", return_value=entry), \
                 patch.object(camera.os, "open", return_value=12) as opened, \
                 patch.object(camera.os, "close") as closed, \
                 patch.object(camera.subprocess, "run") as execute:
                camera.run(["focus", "640"])
                opened.assert_called_once_with("/dev/video7", camera.os.O_RDWR)
                prefix = ["v4l2-ctl", "-d", "/proc/self/fd/12", "--set-ctrl"]
                self.assertEqual(execute.call_args_list, [
                    call(prefix + [setting], pass_fds=(12,), check=True, stdout=None)
                    for setting in ("focus_auto=0", "focus_absolute=640")])
                closed.assert_called_once_with(12)

    def test_reset_uses_device_defaults_and_restores_automatic_modes(self):
        defaults = dict(brightness=128, contrast=36, saturation=64, hue=0, gamma=120,
                        gain=0, sharpness=2, power_line_frequency=1, backlight_compensation=1,
                        pan_absolute=0, tilt_absolute=0, zoom_absolute=100, focus_absolute=310,
                        exposure_absolute=156, white_balance_temperature=4000,
                        focus_auto=1, exposure_auto=3, white_balance_temperature_auto=1)
        listing = "".join("  %s 0x009a0001 (int) : default=%d value=99\n" % item
                          for item in defaults.items())
        manual = "focus_auto=0,exposure_auto=1,white_balance_temperature_auto=0"
        auto = "focus_auto=1,exposure_auto=3,white_balance_temperature_auto=1"
        for fail_write in (False, True):
            with self.subTest(fail_write=fail_write), patch.object(camera, "v4l2") as execute:
                execute.side_effect = [Mock(stdout=listing.encode()), None,
                                       OSError("write failed") if fail_write else None, None]
                if fail_write:
                    with self.assertRaisesRegex(OSError, "write failed"):
                        camera.reset_defaults(12)
                else:
                    camera.reset_defaults(12)
                read, disable, write, restore = execute.call_args_list
                self.assertEqual(read, call(12, "--list-ctrls", capture_output=True))
                self.assertEqual(disable, call(12, "--set-ctrl", manual))
                expected = {"%s=%d" % item for item in defaults.items()} - set(auto.split(","))
                self.assertEqual(set(write.args[2].split(",")), expected)
                self.assertEqual(restore, call(12, "--set-ctrl", auto))

    def test_layout_preserves_existing_categories_and_groups_every_button(self):
        namespace = {"other": 7, "macros": {"categories": [{"name": "Mine", "id": "mine"}],
                     "stored": [{"name": "NOZZLE_CAMERA_STATUS", "categoryId": "mine", "alias": "Read"}]}}
        merged = layout.merge_layout(namespace)
        self.assertEqual(layout.merge_layout(merged), merged)
        macros = merged["macros"]
        status = macros["stored"][0]
        self.assertEqual((status["categoryId"], status["alias"]), ("mine", "Read"))
        ids = {item["id"]: item["name"] for item in macros["categories"]}
        groups = {item["name"]: ids[item["categoryId"]] for item in macros["stored"]}
        self.assertEqual(groups["NOZZLE_CAMERA_LIGHT_STREAM"], "3DO Camera")
        self.assertEqual(groups["NOZZLE_CAMERA_EXPOSURE"], "3DO Camera Tuning")
        for name in ("VIDEO_MODE", "START_VIDEO", "STOP_VIDEO", "RESET_DEFAULTS"):
            self.assertEqual(groups["NOZZLE_CAMERA_" + name], "3DO Camera")
        self.assertEqual(len(groups), 25)
        self.assertTrue(all(not item["disabledWhilePrinting"] for item in macros["stored"]))
