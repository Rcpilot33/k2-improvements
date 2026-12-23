"""Test cache maintenance against simulated Moonraker and kernel files only."""
from contextlib import redirect_stdout
from io import BytesIO, StringIO
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from threading import Event
import unittest
from unittest.mock import patch

import page_cache as cache

ROOT = Path(__file__).resolve().parents[1]
BASH = shutil.which("bash") or "C:/Program Files/Git/bin/bash.exe"


def reply(**changes):
    status = dict(webhooks=dict(state="ready"), motor_control=dict(motor_ready=True),
                  idle_timeout=dict(state="Ready"), print_stats=dict(state="standby"),
                  pause_resume=dict(is_paused=False), virtual_sdcard=dict(is_active=False))
    status.update({key: dict(target=0) for key in cache.HEATERS})
    status.update(changes)
    return BytesIO(json.dumps({"result": {"status": status}}).encode())


class PageCacheTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        base = Path(directory.name)
        self.drop = base / "sys/vm/drop_caches"
        self.drop.parent.mkdir(parents=True)
        (base / "buddyinfo").write_text("Node 0, zone Normal 572 356 119 44 16 4 1 2 0 0 0\n")
        (base / "vmstat").write_text("drop_pagecache 1\ndrop_slab 0\n")
        for mock in (patch.object(cache, "PROC", base),
                     patch.object(cache, "STATUS_CLOCK", None),
                     patch.object(cache, "DEFERRED_HISTORY", base / "deferred"),
                     patch.object(cache, "HISTORY", base / "history"),
                     patch.object(cache.os, "sysconf", return_value=4096, create=True),
                     patch.object(cache.os, "sync", create=True),
                     patch.object(cache, "urlopen")):
            mock.start()
            self.addCleanup(mock.stop)
        self.output = StringIO()
        output = redirect_stdout(self.output)
        output.__enter__()
        self.addCleanup(output.__exit__, None, None, None)

    def test_stats_show_system_wide_stalls_without_installed_worker(self):
        (cache.PROC / "meminfo").write_text("MemFree: 4596 kB\nWriteback: 0 kB\n")
        (cache.PROC / "vmstat").write_text(
            "allocstall_normal 2\nallocstall_high 0\nallocstall_movable 42\n"
            "pgscan_direct 2422\ncompact_stall 7\n")
        cache.diagnostics()
        out = self.output.getvalue()
        self.assertIn("119, capacity 383", out)
        self.assertIn("MemFree: 4596 kB", out)
        self.assertIn("Allocation stalls since boot: 44 (normal=2 high=0 movable=42)", out)
        cache.urlopen.assert_not_called()
        cache.os.sync.assert_not_called()
        self.assertFalse(self.drop.exists())

    def test_stall_counter_formats_and_unavailable_data(self):
        vmstat = cache.PROC / "vmstat"
        for data, expected in (
                ("allocstall 0\n", "0"),
                ("allocstall 12\nallocstall_normal 10\nallocstall_movable 2\n", "12"),
                ("allocstall_dma32 2\nallocstall_normal 3\n", "5 (dma32=2 normal=3)"),
                ("pgscan_direct 1\n", "unavailable"),
                ("allocstall_normal 2\nallocstall_high invalid\n", "unavailable"),
                ("allocstall_normal 2\nallocstall_normal 2\n", "unavailable")):
            with self.subTest(data=data):
                vmstat.write_text(data)
                self.assertEqual(cache.allocation_stalls(), expected)
        vmstat.unlink()
        self.assertEqual(cache.allocation_stalls(), "unavailable")

    def test_unsupported_model_never_touches_cache(self):
        with patch.dict(sys.modules, {"fcntl": object()}), \
                patch.object(cache.subprocess, "check_output", return_value=b"unknown"), \
                self.assertRaisesRegex(RuntimeError, "unsupported printer model"):
            cache.main()
        cache.urlopen.assert_not_called()
        cache.os.sync.assert_not_called()
        self.assertFalse(self.drop.exists())

    def test_one_verified_page_only_clear(self):
        cache.urlopen.side_effect = [reply(), reply(idle_timeout={"state": "Idle"})]
        with patch.object(cache, "page_drops", side_effect=[1, 2]):
            cache.clear_once()
        cache.os.sync.assert_called_once_with()
        self.assertEqual(cache.urlopen.call_count, 2)
        self.assertEqual(self.drop.read_text(), "1\n")
        self.assertIn("119, capacity 383", self.output.getvalue())
        self.assertIn("After", self.output.getvalue())

    def test_activity_or_missing_state_before_and_after_sync(self):
        for change in (dict(print_stats={"state": "printing"}), dict(print_stats={"state": "paused"}),
                       dict(motor_control={"motor_ready": False}), dict(webhooks={"state": "startup"}),
                       dict(pause_resume={"is_paused": True}), dict(virtual_sdcard={"is_active": True}),
                       dict(idle_timeout={"state": "Printing"}), dict(heater_bed={}),
                       *({heater: {"target": 45}} for heater in cache.HEATERS)):
            for after in (False, True):
                with self.subTest(change=change, after=after):
                    cache.os.sync.reset_mock()
                    cache.urlopen.side_effect = ([reply()] if after else []) + [reply(**change)]
                    with self.assertRaises((RuntimeError, KeyError)):
                        cache.clear_once()
                    self.assertEqual(cache.os.sync.call_count, int(after))
                    self.assertFalse(self.drop.exists())

    def managed(self, **changes):
        defaults = dict(k2_memory=dict(stationary=True, quiet_seconds=11, monitor=True,
                                       batching=True),
                        motion_report=dict(live_velocity=0., live_extruder_velocity=0.),
                        heater_bed=dict(target=100), extruder=dict(target=250),
                        **{"heater_generic chamber_heater": {"target": 50}})
        defaults.update(changes)
        return reply(**defaults)

    def test_managed_preheat_is_allowed_and_history_resets_deadline(self):
        with patch.object(cache, "HISTORY", cache.PROC / "history"), \
                patch.object(cache, "page_drops", side_effect=[4, 5]), \
                patch.object(cache.time, "monotonic", return_value=1200.):
            cache.urlopen.side_effect = [self.managed(), self.managed()]
            self.assertTrue(cache.clear_once(True))
            self.assertEqual(cache.last_clear(), 1200.)
            self.assertEqual(self.drop.read_text(), "1\n")
            for _ in range(40):
                cache.record(100, 200, "scheduled")
            self.assertEqual(len(cache.history()), 20)

    def test_managed_rechecks_every_guard_after_sync(self):
        for change in (dict(motion_report=dict(live_velocity=1, live_extruder_velocity=0)),
                       dict(motion_report=dict(live_velocity=0, live_extruder_velocity=-2)),
                       dict(k2_memory={}), dict(motion_report={}),
                       dict(k2_memory=dict(stationary=False, quiet_seconds=12, monitor=True, batching=True)),
                       dict(k2_memory=dict(stationary=True, quiet_seconds=9, monitor=True, batching=True)),
                       dict(print_stats=dict(state="printing")), dict(pause_resume=dict(is_paused=True)),
                       dict(virtual_sdcard=dict(is_active=True)), dict(idle_timeout=dict(state="Printing"))):
            cache.urlopen.side_effect = [self.managed(), self.managed(**change)]
            with self.assertRaises((RuntimeError, KeyError)):
                cache.clear_once(True)
            self.assertFalse(self.drop.exists())

    def test_scheduled_guard_and_shutdown_during_sync(self):
        stop = Event()
        mem = cache.PROC / "meminfo"
        with patch.object(cache, "STATE", cache.PROC), \
                patch.object(cache, "HISTORY", cache.PROC / "history"), \
                patch.object(cache.time, "monotonic", return_value=4000.):
            (cache.PROC / "selected").mkdir()
            for dirty, writeback, buffers in [(4096, 0, 70000), (0, 1, 70000), (0, 0, 50000)]:
                mem.write_text(f"Dirty: {dirty} kB\nWriteback: {writeback} kB\nBuffers: {buffers} kB\n")
                with self.assertRaises(RuntimeError):
                    cache.clear_once(True, stop)
            cache.os.sync.assert_not_called()
            mem.write_text("Dirty: 0 kB\nWriteback: 0 kB\nBuffers: 70000 kB\n")
            cache.urlopen.side_effect = [self.managed(), self.managed()]
            cache.os.sync.side_effect = stop.set
            cache.clear_once(True, stop)
            self.assertFalse(self.drop.exists())

    def test_verify_rejects_missing_or_old_running_timer(self):
        for interval in (None, 1800, 900):
            status = dict(monitor=True, batching=True, print_buffer=None, restart_window=60,
                          restart_handoff=120, maintenance_revision=7)
            if interval is not None:
                status["idle_interval"] = interval
            cache.urlopen.return_value = reply(k2_memory=status)
            with self.subTest(interval=interval):
                if interval == 900:
                    cache.verify()
                else:
                    with self.assertRaisesRegex(RuntimeError, "running idle interval"):
                        cache.verify()
        del status["restart_handoff"]
        cache.urlopen.return_value = reply(k2_memory=status)
        with self.assertRaisesRegex(RuntimeError, "restart handoff"):
            cache.verify()
        del status["restart_window"]
        cache.urlopen.return_value = reply(k2_memory=status)
        with self.assertRaisesRegex(RuntimeError, "restart clear window"):
            cache.verify()

    def test_verify_rejects_running_v6_worker_after_new_files_are_installed(self):
        status = dict(monitor=True, batching=True, print_buffer=None, idle_interval=900,
                      restart_window=60, restart_handoff=120)
        cache.urlopen.return_value = reply(k2_memory=status)
        with self.assertRaisesRegex(RuntimeError, "Klipper-clock"):
            cache.verify()

    def test_print_uses_klipper_clock_without_accepting_stale_or_future_status(self):
        self.prepare_print()
        self.flag.mkdir()
        cache.STATUS_CLOCK = lambda: 1100.075
        def shifted(eventtime):
            data = json.load(self.printing())
            data['result']['eventtime'] = eventtime
            data['result']['status']['print_stats']['total_duration'] = eventtime - self.job[1]
            return BytesIO(json.dumps(data).encode())
        cache.urlopen.side_effect = [shifted(1100.065), shifted(1100.065)]
        with patch.object(cache, 'page_drops', side_effect=[1, 2]):
            cache.clear_once(True, self.stop, self.job)
        self.assertEqual(self.drop.read_text(), '1\n')
        for eventtime in (1099., 1100.2):
            cache.urlopen.side_effect = [shifted(eventtime)]
            with self.assertRaisesRegex(RuntimeError, 'status age'):
                cache.require_print(self.job)
        cache.STATUS_CLOCK = None
        with self.assertRaisesRegex(RuntimeError, 'clock unavailable'):
            cache.print_timing()

    def test_deferrals_are_rate_limited_and_do_not_postpone_the_next_clear(self):
        now = [1000.]
        class Clock:
            def wait(self, seconds):
                now[0] += seconds
                return now[0] > 2030
        with patch.object(cache.time, 'monotonic', side_effect=lambda: now[0]), \
             patch.object(cache, 'print_enabled', return_value=True), \
             patch.object(cache, 'locked_clear', side_effect=RuntimeError('writeback active: 4 KiB')) as clear:
            cache.monitor(Clock(), lambda: False, lambda: ('job', 0.))
        rows = cache.DEFERRED_HISTORY.read_text().splitlines()
        self.assertEqual([float(row.split()[0]) for row in rows], [1900., 1960., 2020.])
        self.assertTrue(all('writeback active: 4 KiB' in row for row in rows))
        self.assertGreater(clear.call_count, len(rows))
        self.assertFalse(cache.HISTORY.exists())
        self.assertEqual(cache.last_clear(True), 0.)

    def test_deferral_history_is_bounded_and_log_failure_does_not_stop_retries(self):
        for number in range(25):
            cache.record_deferred('reason %d\nextra line' % number)
        rows = cache.DEFERRED_HISTORY.read_text().splitlines()
        self.assertEqual(len(rows), 20)
        self.assertIn('reason 5 extra line', rows[0])
        self.prepare_restart()
        (cache.STATE / 'disabled').rmdir()
        for failure in (OSError('log unavailable'), UnicodeError('invalid log encoding')):
            with patch.object(cache, 'record_deferred', side_effect=failure), \
                 patch.object(cache, 'locked_clear', side_effect=RuntimeError('busy')) as clear:
                self.run_monitor(duration=930, firmware=False)
            self.assertGreater(clear.call_count, 1)

    def prepare_restart(self):
        state = cache.PROC / "memory-management"
        self.restart = cache.PROC / "clear-page-cache-after-restart"
        self.restart.mkdir()
        (state / "selected").mkdir(parents=True)
        (state / "disabled").mkdir()
        for mock in (patch.object(cache, "STATE", state),
                     patch.object(cache, "HISTORY", cache.PROC / "history"),
                     patch.object(cache, "locked_clear", wraps=cache.clear_once),
                     patch.object(cache.time, "monotonic", return_value=1000.)):
            mock.start()
            self.addCleanup(mock.stop)

    def run_monitor(self, duration=100, firmware=True, job=lambda: None, quiet=lambda: True):
        now = cache.time.monotonic
        now.return_value = 1000.
        class Clock(Event):
            def wait(self, seconds):
                now.return_value += seconds
                return now.return_value > 1000 + duration
        cache.monitor(Clock(), quiet, job, firmware_restart=firmware)

    def test_standard_restart_waits_for_motors_and_quiet_then_clears_once(self):
        self.prepare_restart()
        # No meminfo fixture. The restart path does not use the timer threshold.
        cache.urlopen.side_effect = [
            self.managed(motor_control=dict(motor_ready=False)),
            self.managed(k2_memory=dict(monitor=True, batching=True, stationary=True, quiet_seconds=9)),
            self.managed(), self.managed()]
        with patch.object(cache, "page_drops", side_effect=[4, 5]):
            self.run_monitor(quiet=lambda: cache.time.monotonic() > 1010)
        self.assertEqual(cache.last_clear(), 1040.)
        self.assertIn(" firmware-restart ", cache.history()[0])
        self.assertEqual(self.drop.read_text(), "1\n")
        cache.os.sync.assert_called_once()
        self.assertEqual(cache.locked_clear.call_count, 3)

    def test_standard_restart_resets_idle_deadline(self):
        self.prepare_restart()
        (cache.STATE / "disabled").rmdir()
        (cache.PROC / "meminfo").write_text("Dirty: 0 kB\nWriteback: 0 kB\nBuffers: 70000 kB\n")
        cache.urlopen.side_effect = lambda *a, **kw: self.managed()
        with patch.object(cache, "page_drops", side_effect=[4, 5, 5, 6]):
            self.run_monitor(duration=930)
        self.assertEqual([line.split()[0] for line in cache.history()], ["1010.000", "1910.000"])
        self.assertIn(" scheduled ", cache.history()[-1])

    def test_standard_restart_requires_opt_in_and_expires(self):
        self.prepare_restart()
        self.run_monitor(firmware=False)
        self.run_monitor(quiet=lambda: cache.time.monotonic() > 1060)
        self.run_monitor(job=lambda: ("cube", 1000) if cache.time.monotonic() == 1010 else None)
        self.restart.rmdir()
        self.run_monitor()
        self.restart.mkdir()
        (cache.STATE / "selected").rmdir()
        self.run_monitor()
        cache.locked_clear.assert_not_called()

    def test_standard_restart_rechecks_after_sync_and_skips_existing_clear(self):
        self.prepare_restart()
        stop = Event()
        for interrupt in (stop.set, self.restart.rmdir):
            stop.clear()
            cache.os.sync.side_effect = interrupt
            cache.urlopen.side_effect = [self.managed(), self.managed()]
            self.assertFalse(cache.clear_once(True, stop, restart_at=999))
        self.restart.mkdir()
        cache.os.sync.side_effect = None
        for change in (dict(print_stats=dict(state="printing")), dict(pause_resume=dict(is_paused=True)),
                       dict(motion_report=dict(live_velocity=1, live_extruder_velocity=0))):
            cache.urlopen.side_effect = [self.managed(), self.managed(**change)]
            with self.assertRaises(RuntimeError):
                cache.clear_once(True, stop, restart_at=999)
        cache.record(400, 6000, "manual/restart")
        self.assertFalse(cache.clear_once(True, stop, restart_at=999))
        self.assertFalse(self.drop.exists())

    def test_standard_restart_does_not_repeat_unverified_drop(self):
        self.prepare_restart()
        cache.urlopen.side_effect = [self.managed(), self.managed()]
        self.run_monitor()
        self.assertEqual(self.drop.read_text(), "1\n")
        self.assertFalse(cache.history())
        cache.locked_clear.assert_called_once()

    def test_idle_timer_first_deadline_and_repeat(self):
        now = [1230]
        attempts = []
        class Clock:
            def wait(self, seconds):
                now[0] += seconds
                return now[0] > 3030
        def action(managed, stop):
            attempts.append(now[0])
            return True
        with patch.object(cache, "enabled", return_value=True), \
                patch.object(cache, "last_clear", return_value=0), \
                patch.object(cache.time, "monotonic", side_effect=lambda: now[0]), \
                patch.object(cache, "locked_clear", side_effect=action):
            cache.monitor(Clock(), lambda: True)
        self.assertEqual(attempts, [2130, 3030])

    def test_timer_defers_coalesces_and_honors_manual_clear(self):
        now = [0]
        attempts = []
        class Clock:
            def wait(self, seconds):
                now[0] += seconds
                return now[0] > 9010
        def action(managed, stop):
            attempts.append(now[0])
            if len(attempts) == 1:
                raise RuntimeError("writeback")
            return True
        with patch.object(cache, "enabled", return_value=True), \
                patch.object(cache, "last_clear", side_effect=lambda: 7200 if now[0] >= 7200 else 0), \
                patch.object(cache.time, "monotonic", side_effect=lambda: now[0]), \
                patch.object(cache, "locked_clear", side_effect=action):
            cache.monitor(Clock(), lambda: now[0] >= 5400)
        self.assertEqual(attempts, [5400, 5410, 6310, 8100, 9000])

    def test_offline_or_sync_error_leaves_cache_untouched(self):
        cache.urlopen.side_effect = [TimeoutError(), reply()]
        cache.os.sync.side_effect = OSError("sync failed")
        for _ in range(2):
            with self.assertRaises(OSError):
                cache.clear_once()
            self.assertFalse(self.drop.exists())

    def test_unverified_drop_is_reported_without_repeating(self):
        cache.urlopen.side_effect = [reply(), reply()]
        with self.assertRaisesRegex(RuntimeError, "could not be verified"):
            cache.clear_once()
        cache.os.sync.assert_called_once_with()
        self.assertNotIn("cleared once", self.output.getvalue())

    def prepare_print(self):
        self.job = ("cube.gcode", 100.)
        self.stop = Event()
        self.flag = cache.PROC / "print-enabled"
        (cache.PROC / "selected").mkdir()
        (cache.PROC / "meminfo").write_text("Dirty: 48 kB\nWriteback: 0 kB\nBuffers: 90000 kB\n")
        for mock in (patch.object(cache, "STATE", cache.PROC),
                     patch.object(cache, "HISTORY", cache.PROC / "history"),
                     patch.object(cache, "KLIPPY_LOG", cache.PROC / "klippy.log"),
                     patch.object(cache.time, "monotonic", return_value=1100.),
                     patch.object(cache.subprocess, "run")):
            mock.start()
            self.addCleanup(mock.stop)
        cache.subprocess.run.return_value.returncode = 1
        cache.STATUS_CLOCK = cache.time.monotonic
        self.timing()

    def timing(self, carto=True, change=None):
        mcus = ["mcu", "nozzle_mcu", "rpi"] + (["cartographer"] if carto else [])
        counters = " ".join(f"{name}: mcu_awake=0.01 bytes_retransmit=9 bytes_invalid=0 "
                            "stalled_bytes=0" for name in mcus)
        rows = [f"[INFO] Stats {t}: {counters} print_stats: printing sd_pos=123 "
                "buffer_time=2.10 print_stall=2 extruder: target=220\n" for t in (1096, 1099)]
        if change:
            rows[-1] = rows[-1].replace(*change, 1)
        cache.KLIPPY_LOG.write_bytes("".join(rows).encode())

    def printing(self, **changes):
        status = json.load(reply())["result"]["status"]
        status.update(print_stats=dict(state="printing", filename=self.job[0],
                                       total_duration=1000., print_duration=925.,
                                       info=dict(current_layer=35, total_layer=150)),
                      virtual_sdcard=dict(is_active=True), idle_timeout=dict(state="Printing"),
                      k2_memory=dict(monitor=True, batching=True, stationary=False, print_buffer=2.25))
        for heater, target in zip(cache.HEATERS, (220, 55, 0)):
            status[heater] = dict(temperature=target or 30, target=target)
        for key, value in changes.items():
            status[key].update(value)
        return BytesIO(json.dumps({"result": {"status": status, "eventtime": 1100.}}).encode())

    def test_print_requires_its_own_opt_in_and_keeps_cooldown_pending(self):
        self.prepare_print()
        cache.clear_once(True, self.stop, self.job)
        cache.urlopen.assert_not_called()
        self.flag.mkdir()
        (cache.PROC / "disabled").mkdir()
        cache.clear_once(True, self.stop, ("new.gcode", 900.))
        cache.os.sync.assert_not_called()
        cache.urlopen.side_effect = [self.printing(), self.printing(), self.printing()]
        with patch.object(cache, "page_drops", side_effect=[4, 5]):
            self.assertTrue(cache.clear_once(True, self.stop, self.job))
        self.assertEqual(self.drop.read_text(), "1\n")
        self.assertIn(" printing ", cache.history()[-1])
        self.assertEqual(cache.last_clear(), 0)
        self.assertEqual(cache.last_clear(True), 1100.)
        cache.clear_once(True, self.stop, self.job)
        # A manual or protected-restart call never opts into motion.
        with self.assertRaises(RuntimeError):
            cache.clear_once(True)
        cache.os.sync.assert_called_once()

    def test_print_rechecks_same_active_job_and_safety_after_sync(self):
        self.prepare_print()
        self.flag.mkdir()
        self.timing(carto=False)
        for change in (dict(webhooks=dict(state="shutdown")), dict(motor_control=dict(motor_ready=False)),
                       dict(print_stats=dict(state="complete")), dict(print_stats=dict(state="paused")),
                       dict(pause_resume=dict(is_paused=True)), dict(virtual_sdcard=dict(is_active=False)),
                       dict(idle_timeout=dict(state="Ready")), dict(print_stats=dict(filename="other.gcode")),
                       dict(print_stats=dict(total_duration=950)), dict(print_stats=dict(print_duration=899)),
                       dict(print_stats=dict(info=dict(current_layer=1, total_layer=10))),
                       dict(print_stats=dict(info=dict(current_layer=10, total_layer=10))),
                       dict(print_stats=dict(info={})), dict(k2_memory=dict(print_buffer=1.8)),
                       dict(k2_memory=dict(monitor=False)), dict(k2_memory=dict(batching=False)),
                       dict(extruder=dict(temperature=192)), dict(heater_bed=dict(target=80))):
            for after in (False, True):
                with self.subTest(change=change, after=after):
                    cache.os.sync.reset_mock()
                    cache.urlopen.side_effect = ([self.printing()] if after else []) + [self.printing(**change)]
                    with self.assertRaises((RuntimeError, KeyError)):
                        cache.clear_once(True, self.stop, self.job)
                    self.assertEqual(cache.os.sync.call_count, int(after))
                    self.assertFalse(self.drop.exists())

    def test_camera_disable_shutdown_and_missing_status_during_sync(self):
        self.prepare_print()
        self.flag.mkdir()
        for during in ("capture", "disable", "stop", "offline", "disk"):
            with self.subTest(during=during):
                self.stop.clear()
                self.flag.mkdir(exist_ok=True)
                cache.subprocess.run.return_value.returncode = 1
                def interrupt():
                    if during == "capture":
                        cache.subprocess.run.return_value.returncode = 0
                    elif during == "disable":
                        self.flag.rmdir()
                    elif during == "stop":
                        self.stop.set()
                    elif during == "disk":
                        (cache.PROC / "meminfo").write_text("Writeback: 4 kB\n")
                cache.os.sync.side_effect = interrupt
                cache.urlopen.side_effect = [self.printing(), TimeoutError() if during == "offline" else self.printing()]
                if during in ("stop", "disable"):
                    self.assertFalse(cache.clear_once(True, self.stop, self.job))
                else:
                    with self.assertRaises((RuntimeError, TimeoutError)):
                        cache.clear_once(True, self.stop, self.job)
                self.assertFalse(self.drop.exists())
                self.assertEqual(cache.history(), [])

    def test_unstable_or_incomplete_timing_defers_print(self):
        self.prepare_print()
        self.flag.mkdir()
        for change in (("1099:", "1080:"), ("print_stall=2", "print_stall=3"),
                       ("buffer_time=2.10", "buffer_time=1.99"), ("stalled_bytes=0", "stalled_bytes=1"),
                       ("bytes_retransmit=9", "bytes_retransmit=10"), ("bytes_invalid=0", "bytes_invalid=2"),
                       ("nozzle_mcu:", "unknown:"), ("bytes_retransmit=9", "")):
            self.timing(change=change)
            with self.subTest(change=change), self.assertRaises(RuntimeError):
                cache.clear_once(True, self.stop, self.job)
        self.timing()
        content = cache.KLIPPY_LOG.read_bytes()
        cache.KLIPPY_LOG.write_bytes(content.rstrip())
        with self.assertRaisesRegex(RuntimeError, "missing"):
            cache.clear_once(True, self.stop, self.job)
        cache.KLIPPY_LOG.write_bytes(content)
        cache.time.monotonic.return_value = 1110.
        with self.assertRaisesRegex(RuntimeError, "stale"):
            cache.clear_once(True, self.stop, self.job)
        cache.os.sync.assert_not_called()

    def test_unverified_print_clear_waits_a_full_interval(self):
        self.prepare_print()
        self.flag.mkdir()
        cache.urlopen.side_effect = [self.printing(), self.printing()]
        with self.assertRaises(cache.UnverifiedClear):
            cache.clear_once(True, self.stop, self.job)
        self.assertEqual(self.drop.read_text(), "1\n")
        self.assertFalse(cache.history())
        now = [0]
        attempts = []
        class Clock:
            def wait(self, seconds):
                now[0] += seconds
                return now[0] > 1910
        def action(*args):
            attempts.append(now[0])
            raise cache.UnverifiedClear("history unavailable")
        with patch.object(cache, "locked_clear", side_effect=action):
            cache.time.monotonic.side_effect = lambda: now[0]
            cache.monitor(Clock(), lambda: False, lambda: self.job, status_clock=cache.time.monotonic)
        self.assertEqual(attempts, [1000, 1900])

    def test_print_rechecks_counters_across_sync(self):
        self.prepare_print()
        self.flag.mkdir()
        cache.urlopen.side_effect = [self.printing(), self.printing()]
        def stall():
            log = cache.KLIPPY_LOG
            log.write_bytes(log.read_bytes().replace(b"print_stall=2", b"print_stall=3"))
        cache.os.sync.side_effect = stall
        with self.assertRaisesRegex(RuntimeError, "timing changed while syncing"):
            cache.clear_once(True, self.stop, self.job)
        cache.os.sync.assert_called_once()
        self.assertFalse(self.drop.exists())

    def test_print_timer_retries_then_spaces_clears_and_returns_to_idle(self):
        self.prepare_print()
        self.flag.mkdir()
        now = [0]
        attempts = []
        class Clock:
            def wait(self, seconds):
                now[0] += seconds
                return now[0] > 2110
        def action(managed, stop, job=None):
            attempts.append((now[0], job))
            if len(attempts) == 1:
                raise RuntimeError("capture")
            return True
        with patch.object(cache, "locked_clear", side_effect=action):
            cache.time.monotonic.side_effect = lambda: now[0]
            cache.monitor(Clock(), lambda: now[0] >= 2100,
                          lambda: self.job if 100 <= now[0] < 2100 else None)
        self.assertEqual(attempts, [(1000, self.job), (1010, self.job),
                                    (1910, self.job), (2100, None)])


@unittest.skipUnless(Path(BASH).is_file(), "bash required")
class CacheWorkflowTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.base = Path(directory.name)
        self.flag = self.base / "state/clear-page-cache-after-restart"

    def shell(self, script, answers="", success=True, **values):
        env = dict(os.environ, FIXTURE=self.base.as_posix(), TEST_PYTHON=Path(sys.executable).as_posix())
        env.update(values)
        run = subprocess.run([BASH, "-c", """
set -eu
INSTALLER_DIR=$PWD
cd "$FIXTURE"
export MIGRATION_STATE_DIR="$PWD/state"
""" + script], cwd=ROOT, env=env, input=answers.encode(), stdout=subprocess.PIPE,
                             stderr=subprocess.STDOUT, timeout=20)
        self.assertEqual(run.returncode == 0, success, run.stdout)
        return run.stdout.decode()

    def menu(self, answers, carto, model="F012", active=False):
        return self.shell(r"""
. "$INSTALLER_DIR/installer/lib/common.sh"
. "$INSTALLER_DIR/installer/detect/features.sh"
. "$INSTALLER_DIR/installer/menus/workflows.sh"
detect_printer_fw() { echo 1.1.8.0; }
clear() { :; }
migration_pending_component_count() { echo 0; }
is_cartographer() { test "$CARTO" = 1; }
is_prtouch_clean() { return 0; }
menu_factory_reset() { echo "OPEN_RESET"; }
run_extra_name() { echo "EXTRA $1"; }
python3() { echo "called $*"; }
if [ "$ACTIVE" = 1 ]; then is_memory_management() { return 0; }; fi
menu_maintenance
""", answers, CARTO=str(int(carto)), K2_PRINTER_MODEL=model, ACTIVE=str(int(active)))

    def test_print_clear_is_separate_and_requires_an_active_package(self):
        state = self.base / "state/memory-management"
        setting = state / "print-enabled"
        self.menu("7\n8\n\n0\n0\n", True, "F008")
        self.assertFalse(state.exists())
        (state / "selected").mkdir(parents=True)
        (state / "disabled").mkdir()
        self.menu("7\n8\n\n0\n0\n", True, "F008")
        self.assertFalse(setting.exists())
        for carto in (True, False):
            option = 7 if carto else 6
            self.menu(f"{option}\n8\nn\n\n0\n0\n", carto, "F008", True)
            self.assertFalse(setting.exists())
            out = self.menu(f"{option}\n8\ny\n\n0\n0\n", carto, "F008", True)
            self.assertIn("8. Disable clearing during prints", out)
            self.assertTrue(setting.is_dir())
            self.assertTrue((state / "disabled").is_dir())
            self.assertFalse(self.flag.exists())
            self.menu(f"{option}\n8\n\n0\n0\n", carto, "F008")
            self.assertFalse(setting.exists())

    def test_plus_memory_menu_and_independent_persistent_modes(self):
        state = self.base / "state/memory-management"
        for carto in (False, True):
            option = 7 if carto else 6
            output = self.menu(f"{option}\n1\nn\n\n0\n0\n", carto, "F008")
            self.assertIn(f"{option}. Memory management", output)
            self.assertIn("Automatic idle clear (15 minutes)", output)
            self.assertIn("Clear during printing (15 minutes)", output)
            self.assertIn("option 5 covers protected restarts only", output)
            self.assertNotIn("called", output)
            self.assertFalse(state.exists())
        (state / "selected").mkdir(parents=True)
        output = self.menu("7\n4\ny\n\n5\ny\n\n0\n0\n", True, "F008")
        self.assertIn("Enable automatic idle clearing", output)
        self.assertIn("standard and protected resets", output)
        self.assertIn("Disable clearing after firmware restarts", output)
        self.assertTrue((state / "disabled").is_dir())
        self.assertTrue(self.flag.is_dir())
        self.menu("7\n4\ny\n\n0\n0\n", True, "F008")
        self.assertFalse((state / "disabled").exists())
        self.assertTrue(self.flag.is_dir())

    def test_option_two_reads_stats_without_install_or_restart(self):
        for carto in (False, True):
            option = 7 if carto else 6
            out = self.menu(f"{option}\n2\n\n0\n0\n", carto, "F008")
            self.assertIn("2. View memory, fragmentation and allocation stalls", out)
            self.assertIn("page_cache.py --stats", out)
            self.assertEqual(out.count("called "), 1)
            self.assertFalse((self.base / "state/memory-management").exists())

    def test_cache_entry_follows_existing_maintenance_actions(self):
        for carto in (False, True):
            with self.subTest(carto=carto):
                reset = 6 if carto else 5
                output = self.menu("5\n6\n7\n0\n0\n" if carto else "5\n6\n0\n0\n", carto)
                self.assertIn(f"{reset}. Factory reset and cleanup tools", output)
                self.assertEqual(output.count("OPEN_RESET"), 1)
                self.assertEqual(output.count("EXTRA prtouch-cleanup"), int(carto))
                self.assertEqual(output.count("PAGE CACHE MAINTENANCE"), 1)

    def test_menu_preserves_opt_in_and_manual_clear_is_independent(self):
        for carto in (False, True):
            with self.subTest(carto=carto):
                option = 7 if carto else 6
                denied = self.menu(f"{option}\n1\nn\n2\nn\n0\n0\n", carto)
                self.assertIn(f"{option}. Page cache maintenance", denied)
                self.assertIn(f"Select [0-{option}]", denied)
                self.assertNotIn("called", denied)
                self.assertFalse(self.flag.exists())
                once = self.menu(f"{option}\n1\ny\n\n0\n0\n", carto)
                self.assertEqual(once.count("page_cache.py --clear-once"), 1, once)
                self.assertFalse(self.flag.exists())
                enabled = self.menu(f"{option}\n2\ny\n0\n0\n", carto)
                self.assertNotIn("called", enabled)
                self.assertTrue(self.flag.is_dir())
                disabled = self.menu(f"{option}\n2\n0\n0\n", carto)
                self.assertIn("Disable automatic clear", disabled)
                self.assertFalse(self.flag.exists())

    def restart(self, script="klippy_code_restart.sh", fail=False, deferred=False, clear_error=False):
        for marker in ("reset", "checked"):
            (self.base / marker).unlink(missing_ok=True)
        for name in ("firmware_restart.sh", "klippy_code_restart.sh", "stock_nozzle_camera.sh"):
            source = (ROOT / "scripts" / name).read_bytes()
            source = source.replace(b"/tmp/k2-memory-protected.", b"./k2-memory-protected.")
            (self.base / name).write_bytes(source.replace(b"/tmp/k2-klippy-code-restart-required", b"./pending"))
        for name, body in {
            "sleep": "exit 0",
            "klipper": "echo host >> trace",
            "python3": r"""
if [ "$1" = -c ]; then exec "$TEST_PYTHON" "$@"; fi
[ "$1" = -B ] && [ "$3" = --clear-once ] || exit 2
echo clear >> trace
exit "$CLEAR_ERROR"
""",
            "curl": r"""
case "$*" in
    *print_stats*) echo '{"result":{"status":{"print_stats":{"state":"standby"}}}}' ;;
    *firmware_restart*)
        if [ -d state/memory-management/selected ]; then
            test -d ./k2-memory-protected.* || exit 1
        fi
        echo firmware >> trace; printf '{"result":"ok"}\n200'; touch reset ;;
    *motor_ready*) echo motors >> trace; echo '{"motor_ready":true}' ;;
    *printer/info*)
        echo ready >> trace
        if [ -f reset ] && [ "$FAIL_FINAL" = 1 ] && [ -f checked ]; then echo '{"state":"error"}'; exit; fi
        if [ -f reset ]; then touch checked; fi
        echo '{"state":"ready"}' ;;
    *) exit 1 ;;
esac
""",
        }.items():
            file = self.base / name
            file.write_bytes(("#!/bin/sh\n" + body + "\n").encode())
            file.chmod(0o755)
        output = self.shell(r"""
export PATH="$PWD:$PATH" K2_CURL="$PWD/curl" K2_KLIPPER_SERVICE="$PWD/klipper"
export K2_WAIT_FOR_KLIPPY_STARTUP=0 K2_FIRMWARE_RESTART_ATTEMPTS=1
: > trace
sh "$SCRIPT"
""", success=not fail, FAIL_FINAL=str(int(fail)), CLEAR_ERROR=str(int(clear_error)),
                            SCRIPT=script, K2_DEFER_FIRMWARE_RESTART=str(int(deferred)))
        return (self.base / "trace").read_text().splitlines(), output

    def test_host_then_firmware_then_final_checks_then_one_clear(self):
        self.flag.mkdir(parents=True)
        (self.base / "state/memory-management/selected").mkdir(parents=True)
        trace, _ = self.restart()
        self.assertEqual(trace, ["host", "ready", "motors", "firmware", "ready", "motors", "ready", "clear"])
        self.assertFalse(list(self.base.glob("k2-memory-protected.*")))
        self.assertNotIn("clear", self.restart(fail=True)[0])
        self.assertFalse(list(self.base.glob("k2-memory-protected.*")))

    def test_clear_failure_keeps_firmware_success(self):
        self.flag.mkdir(parents=True)
        trace, output = self.restart("firmware_restart.sh", clear_error=True)
        self.assertEqual(trace, ["firmware", "ready", "motors", "ready", "clear"])
        self.assertIn("Protected restart succeeded", output)

    def test_default_deferred_and_failed_restarts_never_clear(self):
        self.assertNotIn("clear", self.restart()[0])
        self.flag.mkdir(parents=True)
        self.assertEqual(self.restart(deferred=True)[0], [])
        self.assertNotIn("clear", self.restart(fail=True)[0])
