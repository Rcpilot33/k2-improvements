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
                     patch.object(cache.os, "sysconf", return_value=4096, create=True),
                     patch.object(cache.os, "sync", create=True),
                     patch.object(cache, "urlopen")):
            mock.start()
            self.addCleanup(mock.stop)
        self.output = StringIO()
        output = redirect_stdout(self.output)
        output.__enter__()
        self.addCleanup(output.__exit__, None, None, None)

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
        from threading import Event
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
        self.assertEqual(attempts, [5400, 5410, 9000])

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

    def menu(self, answers, carto, model="F012"):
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
menu_maintenance
""", answers, CARTO=str(int(carto)), K2_PRINTER_MODEL=model)

    def test_plus_memory_menu_and_independent_persistent_modes(self):
        state = self.base / "state/memory-management"
        for carto in (False, True):
            option = 7 if carto else 6
            output = self.menu(f"{option}\n1\nn\n\n0\n0\n", carto, "F008")
            self.assertIn(f"{option}. Memory management", output)
            self.assertNotIn("called", output)
            self.assertFalse(state.exists())
        (state / "selected").mkdir(parents=True)
        output = self.menu("7\n4\ny\n\n5\ny\n\n0\n0\n", True, "F008")
        self.assertIn("Enable automatic idle clearing", output)
        self.assertTrue((state / "disabled").is_dir())
        self.assertTrue(self.flag.is_dir())
        self.menu("7\n4\ny\n\n0\n0\n", True, "F008")
        self.assertFalse((state / "disabled").exists())
        self.assertTrue(self.flag.is_dir())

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
    *firmware_restart*) echo firmware >> trace; printf '{"result":"ok"}\n200'; touch reset ;;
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
        trace, _ = self.restart()
        self.assertEqual(trace, ["host", "ready", "motors", "firmware", "ready", "motors", "ready", "clear"])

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
