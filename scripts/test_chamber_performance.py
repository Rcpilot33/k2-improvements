"""Measure synthetic stock counters without touching camera devices."""
from contextlib import redirect_stdout
from io import StringIO
import unittest
from unittest.mock import patch

import chamber_performance as camera


class CameraMeasurement(unittest.TestCase):
    def measure(self, counters, devices):
        samples = [(0, [0] * 8, 0, 0, 200, {}), (5, [50] * 8, 625, 3300, 220, {})]
        out = StringIO()
        with patch.object(camera, "check_model"), patch.object(camera, "stock", return_value=(1, 2)), \
                patch.object(camera, "identify", side_effect=devices), \
                patch.object(camera, "system", side_effect=samples), \
                patch.object(camera, "uvc_counts", side_effect=counters), \
                patch.object(camera.time, "monotonic", side_effect=[0, 5]), \
                patch.object(camera.time, "sleep"), redirect_stdout(out):
            camera.performance()
        return out.getvalue()

    def test_stock_camera_and_system_rates(self):
        result = self.measure([(100, 200), (175, 3200)], [3, 3])
        self.assertIn("15.00 fps, 600.0 empty responses/s", result)
        self.assertIn("IRQ/s 125.0  requests/s 660.0", result)

    def test_reconnected_or_stalled_camera(self):
        for frames, device in ((100, 3), (175, 4)):
            with self.assertRaises(RuntimeError):
                self.measure([(100, 200), (frames, 3200)], [3, device])
