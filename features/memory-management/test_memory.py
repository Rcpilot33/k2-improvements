"""Offline tests using a real rotating logger and simulated Klipper lifecycle."""
import logging
import logging.handlers
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, patch

import k2_memory as mm
import configure


def message(msg="GET_BOX_STATE", level=logging.INFO, module="reactor", func="invoke"):
    return logging.LogRecord("root", level, module + ".py", 1, msg, (), None, func)


class Fixture(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        for name, path in (("PENDING_RESET", "pending"), ("RESTART_GUARDS", "guards"),
                           ("PROC", "proc"), ("STATE", "memory")):
            mock = patch.object(mm, name, self.root / path)
            mock.start()
            self.addCleanup(mock.stop)
        self.log = self.root / "klippy.log"
        self.handler = logging.handlers.TimedRotatingFileHandler(str(self.log), when="midnight")
        self.handler.bg_thread = threading.current_thread()
        self.addCleanup(self.handler.close)
        self.batch = mm.LogBatch(self.handler)
        self.addCleanup(self.batch.stop)

    def test_info_deadline_and_normal_error(self):
        self.batch.start()
        self.handler.handle(message())
        until = time.monotonic() + 2
        while time.monotonic() < until and not self.log.read_text():
            time.sleep(.01)
        self.assertEqual(self.log.read_text(), "GET_BOX_STATE\n")
        self.handler.handle(message("ordinary", logging.ERROR))
        self.assertEqual(self.log.read_text(), "GET_BOX_STATE\nordinary\n")
        self.batch.stop()
        self.batch.thread.join(1)
        self.assertFalse(self.batch.thread.is_alive())
        self.assertNotIn("emit", vars(self.handler))

    def test_pair_order_bounds_and_restore(self):
        self.batch.start()
        records = [message(mm.PROBES[0]),
                   message("b'buf_len = 0x0'", 40, "__init__", "logging_callback"),
                   message("Serial_485: got #unknown", 30, "threading", "run"),
                   message("unrelated warning", 30),
                   message("cmd[" + "x" * 4096), message()]
        for record in records * 100:
            self.handler.handle(record)
            self.assertLessEqual(self.batch.size, 4096)
        self.batch.stop()
        self.assertEqual(self.log.read_text().splitlines(), [r.msg for r in records] * 100)

    def test_cross_midnight(self):
        self.batch.start()
        self.handler.handle(message())
        self.handler.rolloverAt = int(time.time()) - 1
        self.handler.handle(message("normal"))
        backup, = self.root.glob("klippy.log.*")
        self.assertEqual(backup.read_text(), "GET_BOX_STATE\n")
        self.assertEqual(self.log.read_text(), "normal\n")

    def test_standard_reset_detection_ignores_stale_protected_guards(self):
        cfg = Mock()
        printer = cfg.get_printer()
        proc = self.root / "proc"
        with patch.object(mm, "RESTART_GUARDS", self.root), patch.object(mm, "PROC", proc):
            for reason in ("startup", "restart", None, "firmware_restart"):
                printer.get_start_args.return_value = {"start_reason": reason}
                self.assertEqual(mm.load_config(cfg).standard_reset, reason == "firmware_restart")
            guard = self.root / "k2-memory-protected.123"
            guard.mkdir()
            self.assertTrue(mm.load_config(cfg).standard_reset)
            (proc / "123").mkdir(parents=True)
            protected = mm.load_config(cfg)
            guard.rmdir()
            self.assertFalse(protected.standard_reset)
            self.assertTrue(mm.load_config(cfg).standard_reset)

    def enable_handoff(self):
        self.option = self.root / "clear-page-cache-after-restart"
        self.option.mkdir()
        (mm.STATE / "selected").mkdir(parents=True)
        self.boot = mm.PROC / "sys/kernel/random/boot_id"
        self.boot.parent.mkdir(parents=True)
        self.boot.write_text("boot1\n")
        mm.RESTART_GUARDS.mkdir()

    def lifecycle(self, reason):
        config = Mock()
        printer = config.get_printer()
        printer.get_start_args.return_value = {"start_reason": reason}
        handlers = {}
        printer.register_event_handler.side_effect = handlers.__setitem__
        worker = mm.load_config(config)
        self.addCleanup(worker.disconnect)
        return worker, handlers

    def check_ready(self, reason, expected):
        worker, events = self.lifecycle(reason)
        with patch.object(mm, "LogBatch"), patch.object(mm.threading, "Thread"), \
                patch.object(mm.importlib.util, "spec_from_file_location"), \
                patch.object(mm.importlib.util, "module_from_spec") as module:
            events["klippy:ready"]()
            worker.worker.start.assert_called_once()
            worker.maintain()
            monitor = module.return_value.monitor
            monitor.assert_called_once()
            self.assertIs(monitor.call_args.kwargs["firmware_restart"], expected)
        self.assertFalse(mm.PENDING_RESET.exists())

    def test_failed_connect_then_fresh_process_claims_restart_once(self):
        self.enable_handoff()
        with patch.object(mm.time, "monotonic_ns", return_value=100_000_000_000) as clock:
            _, running = self.lifecycle("startup")
            running["klippy:firmware_restart"]()
            running["klippy:disconnect"]()
            # RC1 failed MCU configuration before klippy:ready. A new
            # process came up with start_reason=startup 53 seconds later.
            _, failed = self.lifecycle("firmware_restart")
            failed["klippy:disconnect"]()
            self.assertTrue(mm.PENDING_RESET.exists())
            clock.return_value += 53_000_000_000
            self.check_ready("startup", True)
            self.check_ready("startup", False)

    def test_normal_reset_drains_handoff_and_plain_restart_does_not_claim(self):
        self.enable_handoff()
        for reason in ("firmware_restart", "restart", None):
            mm.remember_restart()
            self.check_ready(reason, reason == "firmware_restart")
            self.check_ready("startup", False)

    def test_handoff_requires_selection_and_excludes_protected_resets(self):
        self.enable_handoff()
        for setting in (self.option, mm.STATE / "selected"):
            setting.rmdir()
            mm.remember_restart()
            self.assertFalse(mm.PENDING_RESET.exists())
            setting.mkdir()
        mm.remember_restart()
        guard = mm.RESTART_GUARDS / "k2-memory-protected.123"
        guard.mkdir()
        (mm.PROC / "123").mkdir()
        self.check_ready("startup", False)
        mm.remember_restart()
        self.assertFalse(mm.PENDING_RESET.exists())
        self.check_ready("firmware_restart", False)
        guard.rmdir()
        mm.remember_restart()
        self.check_ready("startup", True)

    def test_handoff_rejects_stale_future_different_boot_and_partial_records(self):
        self.enable_handoff()
        with patch.object(mm.time, "monotonic_ns", return_value=200_000_000_000):
            for stamp in ("boot1 79999999999\n", "boot1 200000000001\n",
                          "boot2 199000000000\n", "boot1 199000000000"):
                mm.PENDING_RESET.write_text(stamp)
                self.check_ready("startup", False)
            mm.PENDING_RESET.write_text("bad\n")
            with self.assertLogs(level="WARNING"):
                self.check_ready("startup", False)
            mm.PENDING_RESET.write_text("boot1 80000000000\n")
            self.check_ready("startup", True)

    def test_handoff_io_failure_does_not_break_standard_reset(self):
        self.enable_handoff()
        with patch.object(mm, "PENDING_RESET", self.root / "missing" / "pending"):
            with self.assertLogs(level="WARNING"):
                mm.remember_restart()
            self.check_ready("firmware_restart", True)

    def test_worker_restarts_and_motion(self):
        cfg = Mock()
        printer = cfg.get_printer()
        printer.bglogger = self.handler
        entries = {key: Mock() for key in ("toolhead", "gcode", "idle_timeout", "print_stats")}
        printer.lookup_object.side_effect = entries.__getitem__
        mutex = entries["gcode"].get_mutex()
        mutex.test.return_value = False
        entries["idle_timeout"].get_status.return_value = {"state": "Ready"}
        entries["print_stats"].state = "standby"
        tool = entries["toolhead"]
        tool.G29_flag = False
        tool.check_busy.return_value = (10., 21., True)
        state = self.root / "memory"
        state.mkdir()
        # Load the shipped helper at each ready event. Its first deadline
        # is 15 minutes away, and disconnect wakes it without a cache drop.
        (state / "page_cache.py").write_bytes(
            (configure.ROOT / "scripts/page_cache.py").read_bytes())
        with patch.object(mm, "STATE", state):
            for _ in range(3):
                active = mm.load_config(cfg)
                active.ready()
                self.addCleanup(active.disconnect)
                until = time.monotonic() + 2
                while not active.helper_ready and time.monotonic() < until:
                    time.sleep(.01)
                self.assertTrue(active.get_status(1.)["batching"])
                self.assertTrue(active.get_status(11.)["monitor"])
                self.assertEqual(active.get_status(11.)["idle_interval"], 900)
                self.assertEqual(active.get_status(11.)["restart_window"], 60)
                self.assertEqual(active.get_status(11.)["restart_handoff"], 120)
                self.assertEqual(active.get_status(11.)["maintenance_revision"], 7)
                self.assertEqual(active.get_status(11.)["quiet_seconds"], 10.)
                for args in ((10., 21., False), (22., 21., True)):
                    tool.check_busy.return_value = args
                    self.assertFalse(active.get_status(12.)["stationary"])
                tool.check_busy.return_value = (10., 21., True)
                mutex.test.return_value = True
                self.assertFalse(active.get_status(13.)["stationary"])
                mutex.test.return_value = False
                tool.G29_flag = True
                self.assertFalse(active.get_status(14.)["stationary"])
                tool.G29_flag = False
                self.assertEqual(active.get_status(15.)["quiet_seconds"], 0.)
                tool.check_busy.return_value = (24., 25., True)
                self.assertEqual(active.get_status(30.)["quiet_seconds"], 1.)
                tool.check_busy.return_value = (10., 21., True)
                entries["print_stats"].state = "paused"
                self.assertFalse(active.get_status(31.)["stationary"])
                self.assertIsNone(active.print_job)
                entries["print_stats"].state = "printing"
                entries["print_stats"].print_start_time = 25.
                entries["print_stats"].filename = "cube.gcode"
                entries["idle_timeout"].get_status.return_value = {"state": "Printing"}
                tool.check_busy.return_value = (32.5, 30., False)
                self.assertEqual(active.get_status(32.)["print_buffer"], 2.5)
                self.assertEqual(active.print_job, ("cube.gcode", 25.))
                tool.G29_flag = True
                self.assertIsNone(active.get_status(33.)["print_buffer"])
                self.assertIsNone(active.print_job)
                tool.G29_flag = False
                entries["idle_timeout"].get_status.return_value = {"state": "Ready"}
                tool.check_busy.return_value = (10., 21., True)
                entries["print_stats"].state = "standby"
                active.disconnect()
                active.worker.join(2)
                self.assertFalse(active.worker.is_alive())
                self.assertNotIn("emit", vars(self.handler))

    def test_worker_supplies_reactor_clock_to_the_installed_helper(self):
        cfg = Mock()
        active = mm.load_config(cfg)
        helper = Mock(INTERVAL=900, RESTART_WINDOW=60, MAINTENANCE_REVISION=7)
        with patch.object(mm.importlib.util, 'spec_from_file_location'), \
             patch.object(mm.importlib.util, 'module_from_spec', return_value=helper):
            active.maintain()
        self.assertIs(helper.monitor.call_args.kwargs['status_clock'], active.reactor.monotonic)
        self.assertEqual(active.maintenance_revision, 7)

    def test_custom_files_and_disabled_settings_survive(self):
        cfg, klip, state = [self.root / s for s in ("cfg", "klipper", "state")]
        (klip / "klippy/extras").mkdir(parents=True)
        (cfg / "custom").mkdir(parents=True)
        (cfg / "printer.cfg").write_text("[printer]\n")
        main = cfg / "custom/main.cfg"
        main.write_text("# custom\n[include overrides.cfg]\n")
        (state / "disabled").mkdir(parents=True)
        section = cfg / "custom/k2_memory.cfg"
        section.write_text("# user file\n")
        with self.assertRaises(RuntimeError):
            configure.configure("install", cfg, klip, state)
        self.assertEqual(section.read_text(), "# user file\n")
        section.unlink()
        for _ in range(2):
            configure.configure("install", cfg, klip, state)
            self.assertTrue(configure.configure("check", cfg, klip, state))
        self.assertEqual(main.read_text().count("[include k2_memory.cfg]"), 1)
        configure.configure("remove", cfg, klip, state)
        self.assertTrue((state / "disabled").is_dir())
        self.assertFalse((state / "selected").exists())
        self.assertFalse(section.exists())
        self.assertTrue(main.read_text().startswith("# custom\n"))
        self.assertNotIn("[include k2_memory.cfg]", main.read_text().splitlines())
