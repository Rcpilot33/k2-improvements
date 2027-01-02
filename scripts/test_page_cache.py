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
        defaults = dict(k2_memory=dict(stationary=True, quiet_seconds=11, restart_only=True),
                        motion_report=dict(live_velocity=0., live_extruder_velocity=0.))
        defaults.update(changes)
        return reply(**defaults)

    def test_managed_rejects_every_heater_before_and_after_sync(self):
        for heater in cache.HEATERS:
            for order in (0, 1):
                cache.urlopen.side_effect = [self.managed()] * order + [self.managed(**{heater: dict(target=1)})]
                with self.assertRaisesRegex(RuntimeError, "heater targets"):
                    cache.clear_once(True)
                self.assertFalse(self.drop.exists())

    def test_protected_setting_rechecked_after_sync(self):
        self.prepare_restart()
        cache.os.sync.side_effect = self.restart.rmdir
        cache.urlopen.side_effect = [self.managed(), self.managed()]
        self.assertFalse(cache.clear_once(True, protected=True))
        self.assertFalse(self.drop.exists())

    def test_persisted_restart_hook_requires_known_model_and_current_firmware(self):
        log = cache.PROC / "upgrade.log"
        with patch.object(cache, "UPGRADE_LOG", log), \
                patch.object(cache.subprocess, "check_output") as model:
            model.return_value = b"F008"
            log.write_text("sys = 1.1.8.0\n")
            self.assertTrue(cache.restart_supported())
            for version in ("1.1.8.2", "1.1.8.0-test", "1.1.8.0.1", "1.1.7.0"):
                log.write_text("sys = 1.1.8.0\nsys = " + version)
                self.assertFalse(cache.restart_supported())
            log.write_text("sys = 1.1.8.0\n")
            model.return_value = b"F012"
            self.assertFalse(cache.restart_supported())

    def prepare_restart(self):
        state = cache.PROC / "memory-management"
        self.restart = cache.PROC / "clear-page-cache-after-restart"
        self.restart.mkdir()
        (state / "selected").mkdir(parents=True)
        (state / "disabled").mkdir()
        for mock in (patch.object(cache, "STATE", state),
                     patch.object(cache, "restart_supported", return_value=True),
                     patch.object(cache, "HISTORY", cache.PROC / "history"),
                     patch.object(cache, "locked_clear", wraps=cache.clear_once),
                     patch.object(cache.time, "monotonic", return_value=1000.)):
            mock.start()
            self.addCleanup(mock.stop)

    def run_monitor(self, duration=100):
        now = cache.time.monotonic
        now.return_value = 1000.
        class Clock(Event):
            def wait(self, seconds):
                now.return_value += seconds
                return now.return_value > 1000 + duration
        cache.monitor(Clock())

    def test_standard_restart_waits_for_motors_and_quiet_then_clears_once(self):
        self.prepare_restart()
        # No meminfo fixture. The restart path does not use the timer threshold.
        cache.urlopen.side_effect = [
            self.managed(motor_control=dict(motor_ready=False)),
            self.managed(k2_memory=dict(restart_only=True, stationary=True, quiet_seconds=9)),
            self.managed(), self.managed()]
        with patch.object(cache, "page_drops", side_effect=[4, 5]):
            self.run_monitor()
        self.assertEqual(cache.last_clear(), 1030.)
        self.assertIn(" firmware-restart ", cache.history()[0])
        self.assertEqual(self.drop.read_text(), "1\n")
        cache.os.sync.assert_called_once()
        self.assertEqual(cache.locked_clear.call_count, 3)

    def test_standard_restart_requires_opt_in_and_expires(self):
        self.prepare_restart()
        cache.urlopen.side_effect = TimeoutError()
        self.run_monitor()
        self.assertEqual(cache.locked_clear.call_count, 6)
        cache.locked_clear.reset_mock()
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
        with self.assertRaises(cache.UnverifiedClear):
            self.run_monitor()
        self.assertEqual(self.drop.read_text(), "1\n")
        self.assertFalse(cache.history())
        cache.locked_clear.assert_called_once()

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

    def menu(self, answers, carto, model="F012", active=False, firmware="1.1.8.0"):
        return self.shell(r"""
. "$INSTALLER_DIR/installer/lib/common.sh"
. "$INSTALLER_DIR/installer/detect/features.sh"
. "$INSTALLER_DIR/installer/menus/workflows.sh"
detect_installed_firmware() { echo "$FW"; }
clear() { :; }
migration_pending_component_count() { echo 0; }
is_cartographer() { test "$CARTO" = 1; }
is_prtouch_clean() { return 0; }
menu_factory_reset() { echo "OPEN_RESET"; }
run_extra_name() { echo "EXTRA $1"; }
python3() { echo "called $*"; }
if [ "$ACTIVE" = 1 ]; then is_memory_management() { return 0; }; fi
menu_maintenance
""", answers, CARTO=str(int(carto)), K2_PRINTER_MODEL=model, ACTIVE=str(int(active)), FW=firmware)

    def test_plus_single_toggle_and_history(self):
        for carto in (False, True):
            option = 7 if carto else 6
            out = self.menu(f"{option}\n3\nn\n0\n0\n", carto, "F008")
            self.assertIn("install the hook", out)
            self.assertFalse(self.flag.exists())
            self.assertNotIn("15 minutes", out)
            self.assertNotIn("during prints", out)
            out = self.menu(f"{option}\n3\ny\n\n4\n\n0\n0\n", carto, "F008", True)
            self.assertTrue(self.flag.is_dir())
            self.assertIn("page_cache.py --history", out)
            self.menu(f"{option}\n3\n\n0\n0\n", carto, "F008", True)
            self.assertFalse(self.flag.exists())

    def test_option_one_reads_stats_without_install_or_restart(self):
        for carto in (False, True):
            option = 7 if carto else 6
            out = self.menu(f"{option}\n1\n\n0\n0\n", carto, "F008")
            self.assertIn("1. View memory, fragmentation and allocation stalls", out)
            self.assertIn("page_cache.py --stats", out)
            self.assertEqual(out.count("called "), 1)
            self.assertFalse((self.base / "state/memory-management").exists())

    def test_cache_menu_stats_before_and_after_upgrade_are_read_only(self):
        state = self.base / "state"
        for upgraded in (False, True):
            if upgraded:
                self.flag.mkdir(parents=True)
                receipt = state / "completed-migrations"
                receipt.write_text("k2-plus-memory-restart-only-v8\n")
            for model, fw in (("F008", "1.1.8.2"), ("F012", "1.1.8.3")):
                for carto in (False, True):
                    with self.subTest(model=model, carto=carto, upgraded=upgraded):
                        option = 7 if carto else 6
                        out = self.menu(f"{option}\n3\n\n0\n0\n", carto, model, firmware=fw)
                        self.assertIn("3. View memory, fragmentation and allocation stalls", out)
                        self.assertIn("page_cache.py --stats", out)
                        self.assertEqual(out.count("called "), 1)
                        self.assertEqual(self.flag.is_dir(), upgraded)
                        self.assertFalse((state / "memory-management").exists())
                        if upgraded:
                            self.assertEqual(receipt.read_text(), "k2-plus-memory-restart-only-v8\n")

    def test_standard_maintenance_ends_at_reset_even_with_old_settings(self):
        for upgraded in (False, True):
            if upgraded:
                self.flag.mkdir(parents=True)
                receipt = self.flag.parent / "completed-migrations"
                receipt.write_text("k2-plus-memory-restart-only-v8\n")
            for carto in (False, True):
                reset = 6 if carto else 5
                out = self.menu(f"{reset + 1}\ndisabled\n{reset}\n0\n", carto, "F021", firmware="1.1.8.3")
                self.assertIn(f"Select [0-{reset}]", out)
                self.assertIn("OPEN_RESET", out)
                for entry in ("page cache", "memory management", "kernel and firmware", "called "):
                    self.assertNotIn(entry, out.lower())
                self.assertEqual(self.flag.exists(), upgraded)
                if upgraded:
                    self.assertEqual(receipt.read_text(), "k2-plus-memory-restart-only-v8\n")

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
[ "$1" = -B ] && [ "$3" = --protected-restart ] || exit 2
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
