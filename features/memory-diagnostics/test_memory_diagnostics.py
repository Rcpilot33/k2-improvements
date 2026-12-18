import importlib.util
import inspect
import os
import tempfile
import unittest
from unittest.mock import MagicMock
from pathlib import Path


MODULE_PATH = Path(__file__).with_name("memory_diagnostics.py")
INSTALLER_PATH = Path(__file__).with_name("install.sh")
SPEC = importlib.util.spec_from_file_location("memory_diagnostics", MODULE_PATH)
MEMORY_DIAGNOSTICS = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MEMORY_DIAGNOSTICS)


class ParserTests(unittest.TestCase):
    def test_disconnect_stops_the_waiting_worker(self):
        config = MagicMock()
        config.getfloat.side_effect = lambda name, default, **kwargs: default
        config.getint.side_effect = lambda name, default, **kwargs: default
        diagnostics = MEMORY_DIAGNOSTICS.MemoryDiagnostics(config)
        event, handler = config.get_printer.return_value.register_event_handler.call_args.args
        self.assertEqual(event, "klippy:disconnect")
        handler()
        self.assertFalse(diagnostics.worker.is_alive())
        diagnostics.reactor.unregister_timer.assert_called_once_with(diagnostics.timer)

    def test_reactor_callback_only_queues_background_work(self):
        source = inspect.getsource(MEMORY_DIAGNOSTICS.MemoryDiagnostics._sample)
        self.assertIn("put_nowait", source)
        self.assertNotIn("read_key_values", source)
        self.assertNotIn("read_pagetypeinfo", source)
        self.assertNotIn("read_process_rss", source)
        self.assertNotIn("self._write", source)

    def test_installer_can_defer_shared_code_restart(self):
        source = INSTALLER_PATH.read_text(encoding="utf-8")
        self.assertIn('K2_DEFER_FIRMWARE_RESTART:-0', source)
        self.assertIn("/tmp/k2-klippy-code-restart-required", source)

    def test_key_values_only_return_requested_integer_fields(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "meminfo"
            path.write_text(
                "MemTotal: 512000 kB\nMemFree: 9000 kB\nIgnored: 7 kB\n",
                encoding="utf-8",
            )
            self.assertEqual(
                MEMORY_DIAGNOSTICS.read_key_values(
                    str(path), ("MemTotal", "MemFree")),
                {"MemTotal": 512000, "MemFree": 9000},
            )

    def test_buddyinfo_preserves_all_orders(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "buddyinfo"
            path.write_text(
                "Node 0, zone Normal 1385 230 0 20 18 1 1 0 0 0 0\n",
                encoding="utf-8",
            )
            self.assertEqual(
                MEMORY_DIAGNOSTICS.read_buddyinfo(str(path)),
                "Normal:1385,230,0,20,18,1,1,0,0,0,0",
            )

    def test_pagetypeinfo_separates_normal_migration_types(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "pagetypeinfo"
            path.write_text(
                "Node 0, zone Normal, type Unmovable 1 5 0 0\n"
                "Node 0, zone Normal, type Movable 1273 165 0 0\n"
                "Node 0, zone DMA, type Movable 9 8 7 6\n",
                encoding="utf-8",
            )
            self.assertEqual(
                MEMORY_DIAGNOSTICS.read_pagetypeinfo(str(path)),
                "Unmovable:1,5,0,0;Movable:1273,165,0,0",
            )


class MonitorTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.monitor = MEMORY_DIAGNOSTICS.FragmentationMonitor(str(self.root), 4)
        self.set_blocks(100, 20)
        (self.root / "meminfo").write_text("AnonPages: 100 kB\nMemAvailable: 230000 kB\n")
        (self.root / "vmstat").write_text("pgsteal_direct 150\noom_kill 1\n")
        (self.root / "self").mkdir()
        (self.root / "self/status").write_text("VmRSS: 41000 kB\n")
        self.assertEqual(self.monitor.tick(0.), [])

    def set_blocks(self, exact, above):
        (self.root / "buddyinfo").write_text(
            "Node 0, zone Normal 120 30 %d %d 0\n" % (exact, above))

    def spawn(self, pid, name, parent=1, start=25, rss=100, minor=200):
        directory = self.root / str(pid)
        directory.mkdir(exist_ok=True)
        fields = ["S", str(parent)] + ["0"] * 20
        fields[7], fields[19], fields[21] = map(str, (minor, start, rss))
        (directory / "stat").write_text("%s (%s) %s\n" % (pid, name, " ".join(fields)))
        return directory

    def test_geometry_excludes_other_zones_and_respects_page_size(self):
        point = MEMORY_DIAGNOSTICS.normal_free_list(
            1, "DMA:0,0,10;Normal:1,2,3,4,5", 4)
        self.assertEqual(point.capacity, 31)
        self.assertEqual(point.larger, 9)
        self.assertEqual(point.free_kb, 516)
        self.assertEqual(MEMORY_DIAGNOSTICS.normal_free_list(
            1, "Normal:1,2,3", 16).capacity, 17)
        self.assertIsNone(MEMORY_DIAGNOSTICS.normal_free_list(1, "DMA:0,1", 4))

    def test_transient_klippy_child_and_recovery(self):
        # A mesh helper begins and exits wholly between two 10-second records.
        pid = 208
        folder = self.spawn(pid, "python (child)", os.getpid())
        rollup = folder / "smaps_rollup"
        rollup.write_text("Private_Clean: 20 kB\nPrivate_Dirty: 40 kB\n"
                          "Shared_Dirty: 99 kB\nPss: 88 kB\n")
        start, = self.monitor.tick(.5)
        self.assertIn("reason=start pid=208 start_ticks=25 name=python__child_", start)
        self.assertIn("pre_cap16=140", start)
        self.assertIn("klippy_rss=41000", start)
        self.spawn(pid, "python (child)", os.getpid(), rss=250, minor=240)
        self.set_blocks(0, 0)
        (self.root / "meminfo").write_text("AnonPages: 45000 kB\n")
        drop, = self.monitor.tick(1.)
        self.assertIn("reason=drop", drop)
        self.assertIn("cap16=0", drop)
        self.assertIn("pgsteal_direct=150", drop)
        self.assertIn("oom_kill=1", drop)
        self.assertIn("zeros=1", self.monitor.interval_fields())
        self.monitor.reset_interval()
        self.set_blocks(92, 20)
        (folder / "stat").unlink()
        end, = self.monitor.tick(1.25)
        for field in ("reason=exit", "low_cap16=0", "low_at=1.000",
                      "peak_rss_kb=1000", "peak_private_kb=60", "peak_pss_kb=88",
                      "peak_anon_kb=45000", "minor_delta=40"):
            self.assertIn(field, end)
        self.assertFalse(self.monitor.active)
        self.assertEqual(self.monitor.tick(11.), [])
        for delay in (10, 60, 300):
            recovery, = self.monitor.tick(1.25 + delay)
            self.assertIn("reason=recovery pid=208", recovery)
            self.assertIn("target_s=%d " % delay, recovery)
            self.assertIn("pre_cap16=140", recovery)
            self.assertIn(" cap16=132 gt16=20 buddy_kb=2832", recovery)
        self.assertFalse(self.monitor.recovery)

    def test_exec_pid_reuse_and_optional_counters(self):
        self.spawn(104, "shell")
        self.assertEqual(self.monitor.tick(.5), [])
        (self.root / "vmstat").unlink()
        self.spawn(104, "ai_capture")
        start, = self.monitor.tick(1.)
        self.assertIn("name=ai_capture", start)
        self.assertIn("oom_kill=-1", start)
        self.spawn(104, "ffmpeg", start=120, rss=2500)
        end, start = self.monitor.tick(1.2)
        self.assertIn("peak_rss_kb=400", end)
        self.assertIn("peak_private_kb=-1", end)
        self.assertIn("start_ticks=120 name=ffmpeg", start)
        (self.root / "104/stat").write_text("invalid")
        end, = self.monitor.tick(1.5)
        self.assertIn("peak_rss_kb=10000", end)
        self.assertEqual(len(self.monitor.recovery), 2)

    def test_unattributed_fragmentation_and_gap_are_visible(self):
        self.set_blocks(10, 0)
        drop, = self.monitor.tick(.75)
        self.assertIn("reason=drop pid=0", drop)
        self.assertIn("pre_cap16=140", drop)
        self.assertEqual(self.monitor.tick(.9), [])
        self.assertIn("max_gap_ms=750", self.monitor.interval_fields())
        self.assertIn("low_cap16=10", self.monitor.interval_fields())
        self.set_blocks(98, 21)
        recovery, = self.monitor.tick(10.75)
        self.assertIn(" cap16=140 ", recovery)
        self.monitor.reset_interval()
        self.assertIn("low_cap16=unknown", self.monitor.interval_fields())

    def test_camera_zero_is_saved_even_after_a_partial_drop(self):
        self.spawn(53, "ai_capture", parent=3879, rss=1266)
        self.monitor.tick(.5)
        self.assertTrue(self.monitor.fast(.6))
        self.set_blocks(60, 0)
        partial, = self.monitor.tick(.6)
        self.assertIn(" cap16=60 ", partial)
        self.set_blocks(0, 0)
        zero, = self.monitor.tick(.7)
        self.assertIn("reason=drop", zero)
        self.assertIn(" cap16=0 ", zero)
        self.assertIn("watched=ai_capture[53]@25:5064", zero)
        self.assertEqual(self.monitor.tick(.8), [])
        self.assertEqual(self.monitor.zeros, 2)
        self.assertFalse(self.monitor.fast(31.))

    def test_worker_delivers_event_between_regular_records_and_stops(self):
        from threading import Event
        from unittest.mock import patch

        config = MagicMock()
        config.getfloat.side_effect = lambda name, default, **kwargs: default
        config.getint.side_effect = lambda name, default, **kwargs: default
        config.get.return_value = str(self.root / "test.log")
        self.spawn(77, "capture")
        written = Event()
        original = MEMORY_DIAGNOSTICS.MemoryDiagnostics._write

        def save(recorder, line):
            original(recorder, line)
            written.set()

        with patch.object(MEMORY_DIAGNOSTICS, "FragmentationMonitor",
                          return_value=self.monitor), patch.object(
                              MEMORY_DIAGNOSTICS.MemoryDiagnostics, "_write", save):
            recorder = MEMORY_DIAGNOSTICS.MemoryDiagnostics(config)
            try:
                self.assertTrue(written.wait(3.))
            finally:
                recorder._disconnect()
        self.assertFalse(recorder.worker.is_alive())
        self.assertIn("reason=start pid=77", (self.root / "test.log").read_text())

    def test_bounded_history_and_process_churn(self):
        for pid in range(101, 141):
            self.spawn(pid, "ffmpeg")
        self.monitor.tick(.5)
        self.assertLessEqual(len(self.monitor.active), 8)
        self.assertGreater(self.monitor.dropped, 0)
        for pid in range(101, 141):
            (self.root / str(pid) / "stat").unlink()
        self.monitor.tick(1.)
        for i in range(50):
            self.monitor.tick(1.1 + i * .03)
        self.assertLessEqual(len(self.monitor.recovery), 8)
        self.assertLessEqual(len(self.monitor.history), 24)

    def test_rotate_before_exceeding_limit(self):
        recorder = MEMORY_DIAGNOSTICS.MemoryDiagnostics.__new__(
            MEMORY_DIAGNOSTICS.MemoryDiagnostics)
        recorder.log_path = str(self.root / "events.log")
        recorder.max_bytes, recorder.backups = 100, 2
        for i in range(8):
            recorder._write(str(i) * 51)
        files = list(self.root.glob("events.log*"))
        self.assertEqual(len(files), 3)
        self.assertTrue(all(path.stat().st_size <= 100 for path in files))
        self.assertEqual((self.root / "events.log.2").read_text(), "5" * 51 + "\n")


if __name__ == "__main__":
    unittest.main()
