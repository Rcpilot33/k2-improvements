"""Offline tests using a simulated Klipper lifecycle."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

import k2_memory as mm
import configure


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
        with patch.object(mm.threading, "Thread"), \
                patch.object(mm.importlib.util, "spec_from_file_location"), \
                patch.object(mm.importlib.util, "module_from_spec") as module:
            events["klippy:ready"]()
            if expected:
                events["klippy:ready"]()
                worker.worker.start.assert_called_once()
                worker.maintain()
                module.return_value.monitor.assert_called_once_with(worker.stop)
            else:
                self.assertIsNone(worker.worker)
                worker.reactor.register_timer.assert_not_called()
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

    def test_no_worker_without_preference_and_no_logging_hooks(self):
        self.enable_handoff()
        self.option.rmdir()
        self.check_ready("firmware_restart", False)
        worker, events = self.lifecycle("startup")
        events["klippy:ready"]()
        worker.printer.bglogger.assert_not_called()
        self.assertTrue(worker.get_status(1)["restart_only"])
        self.assertEqual(worker.get_status(1)["maintenance_revision"], 8)
        events["klippy:shutdown"]()
        self.assertFalse(worker.get_status(2)["restart_only"])

    def test_motion_and_busy_commands_reset_quiet_time(self):
        worker, events = self.lifecycle("startup")
        events["klippy:ready"]()
        worker.toolhead.check_busy.return_value = (0, 30, True)
        worker.toolhead.G29_flag = False
        worker.mutex.test.return_value = False
        obj = worker.printer.lookup_object.return_value
        obj.state = "standby"
        obj.get_status.return_value = {"state": "Ready"}
        self.assertTrue(worker.get_status(1)["stationary"])
        self.assertEqual(worker.get_status(11)["quiet_seconds"], 10)
        worker.mutex.test.return_value = True
        self.assertFalse(worker.get_status(12)["stationary"])
        worker.mutex.test.return_value = False
        worker.toolhead.G29_flag = True
        self.assertFalse(worker.get_status(13)["stationary"])
        worker.toolhead.G29_flag = False
        worker.toolhead.check_busy.return_value = (32, 30, False)
        self.assertFalse(worker.get_status(14)["stationary"])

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
