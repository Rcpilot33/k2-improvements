"""Offline tests of continuous operation, service ownership and rollback."""
import contextlib
import importlib.util
import io
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import struct
import sys
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch
import zipfile

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
try:
    import manage as manager
    import service
    spec = importlib.util.spec_from_file_location("reader", HERE/"__main__.py")
    api = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(api)
finally:
    sys.path.pop(0)


LEGACY_LAUNCHER = b"""#!/bin/sh /etc/rc.common
# k2-improvements managed chamber capture v1
START=99
STOP=01
USE_PROCD=1

start_service() {
    procd_open_instance chamber
    procd_set_param command /usr/bin/python3 -B /mnt/UDISK/bin/k2-chamber-pacing.pyz run
    [ "$action" != boot ] || procd_append_param command boot
    # Give the USB recovery helper time to verify stock hotplug. No restart loop.
    procd_set_param term_timeout 50
    procd_set_param stderr 1
    procd_close_instance
}
"""
BASH = shutil.which("bash") or "C:/Program Files/Git/bin/bash.exe"


@unittest.skipUnless(Path(BASH).is_file(), "bash required")
class LauncherTests(unittest.TestCase):
    def shell(self, script, launcher, **env):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root/"launcher").write_bytes(launcher.encode())
            (root/"worker").write_bytes(b'printf "%s\\n" "$*"\n')
            return subprocess.run([BASH, "-c", script], cwd=tmp, timeout=15,
                                  capture_output=True, text=True,
                                  env=dict(os.environ, MSYS2_ARG_CONV_EXCL="*", **env))

    def test_procd_launches_storage_wait_only_at_boot(self):
        result = self.shell(r'''
set -eu
procd_open_instance() { :; }
procd_close_instance() { :; }
procd_set_param() {
    if [ "$1" = command ]; then shift; echo "$*"; fi
}
. ./launcher
action=boot
start_service
action=start
start_service
''', manager.launcher().decode())
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.splitlines(), [
            " ".join(manager.BOOT_COMMAND),
            "/usr/bin/python3 -B /mnt/UDISK/bin/k2-chamber-pacing.pyz run"])

    def test_storage_wait_and_timeout(self):
        launcher = (manager.launcher().decode().replace("/proc/mounts", "./mounts")
                    .replace(manager.TARGET.as_posix(), "./package.pyz")
                    .replace("/usr/bin/python3", "/bin/sh ./worker")
                    .replace(service.FAILURE.as_posix(), "./failure"))
        for mount, package in [(0, 0), (5, 5), (5, 0), (5, 7), (60, 0), (61, 0), (0, 61)]:
            with self.subTest(mount=mount, package=package):
                result = self.shell(r'''
tick=0
advance() {
    if [ "$tick" = "$MOUNT_AT" ]; then echo 'dev /mnt/UDISK ext4 rw 0 0' > mounts; fi
    if [ "$tick" = "$FILE_AT" ]; then : > package.pyz; fi
}
sleep() {
    [ "$1" = 1 ] || exit 9
    tick=$((tick + 1))
    echo tick
    advance
}
echo 'dev /mnt/UDISK2 ext4 rw 0 0' > mounts
advance
set -- wait-for-storage
( . ./launcher )
status=$?
if [ -e failure ]; then cat failure; fi
exit "$status"
''', launcher, MOUNT_AT=str(mount), FILE_AT=str(package))
                delay = max(mount, package)
                self.assertEqual(result.stdout.count("tick"), min(delay, 60), result.stderr)
                if delay <= 60:
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertEqual(result.stdout.splitlines()[delay:], ["-B ./package.pyz run boot"])
                else:
                    self.assertEqual(result.returncode, 2)
                    self.assertIn("60s waiting for UDISK", result.stdout)
                    self.assertNotIn("run boot", result.stdout)


class ProcessScanTests(unittest.TestCase):
    def setUp(self):
        stack = contextlib.ExitStack()
        self.addCleanup(stack.close)
        self.tasks = stack.enter_context(patch.object(Path, "iterdir"))
        self.link = stack.enter_context(patch.object(os, "readlink"))
        self.sleep = stack.enter_context(patch.object(api.time, "sleep"))
        self.stat = stack.enter_context(patch.object(
            Path, "read_text", return_value="10 (rtc) S " + "0 "*18 + "101"))
        self.cam, self.rtc, self.other = [Path("/proc")/pid for pid in ("9", "10", "11")]

    def test_transient_denial_discards_partial_scan_and_rechecks_listener(self):
        self.tasks.side_effect = [[self.rtc, self.other], [self.rtc]]
        self.link.side_effect = [api.p.RTC, PermissionError(13, "Permission denied", "/proc/11/exe"),
                                 api.p.RTC]
        self.stat.side_effect = ["10 (rtc) S " + "0 "*18 + str(t) for t in (101, 202)]
        self.assertEqual(api.rtc_processes(), {10: 202})
        self.sleep.assert_called_once()

    def test_denied_pid_can_be_a_duplicate(self):
        self.tasks.return_value = [self.rtc, self.other]
        self.link.side_effect = [api.p.RTC, PermissionError(), api.p.RTC, api.p.RTC]
        self.assertEqual(api.rtc_processes(), {10: 101, 11: 101})

    def test_persistent_denial_never_proves_empty_or_unique(self):
        self.tasks.return_value = [self.other]
        self.link.side_effect = PermissionError(13, "Permission denied", "/proc/11/exe")
        with self.assertRaisesRegex(PermissionError, "/proc/11/exe"):
            api.rtc_processes()
        self.tasks.return_value = [self.cam, self.rtc, self.other]
        self.link.side_effect = [api.p.CAM, api.p.RTC, PermissionError()] * 3
        with patch.object(api.p, "stock", return_value=(self.cam, self.rtc)), \
                self.assertRaises(PermissionError):
            api.unique_stock()
        self.assertEqual(self.tasks.call_count, 6)
        self.assertEqual([c.args[0] for c in self.sleep.call_args_list], [.02, .08]*2)

    def test_stock_retry_checks_camera_ownership_again(self):
        self.tasks.return_value = [self.cam, self.rtc, self.other]
        self.link.side_effect = [api.p.CAM, api.p.RTC, PermissionError(),
                                 api.p.CAM, api.p.RTC, api.p.CAM]
        with patch.object(api.p, "stock", return_value=(self.cam, self.rtc)), \
                self.assertRaisesRegex(RuntimeError, "process ownership"):
            api.unique_stock()

    def test_no_wait_on_normal_scan_or_vanished_pid(self):
        self.tasks.return_value = [self.cam, self.rtc, self.other]
        self.link.side_effect = [api.p.CAM, api.p.RTC, ProcessLookupError()]
        self.assertEqual(api.rtc_processes(), {10: 101})
        self.sleep.assert_not_called()


class ViewerStartupTests(unittest.TestCase):
    def setUp(self):
        stack = contextlib.ExitStack()
        self.addCleanup(stack.close)
        self.now = 0
        self.launched = self.closed = 0
        self.proc = Mock(pid=31)
        self.proc.poll.return_value = None
        self.stock = {30: 100}
        self.both = {30: 100, 31: 101}
        self.api = Mock()
        self.api.rtc_processes.side_effect = self.scan
        self.after_launch = lambda: self.stock if self.closed else self.both
        stack.enter_context(patch.object(service, "child", self.child))
        stack.enter_context(patch.object(service, "time", monotonic=lambda: self.now,
                                         sleep=self.sleep))
        stack.enter_context(patch.object(service.p, "STOP", False))

    def sleep(self, delay):
        self.now += delay
        self.assertLess(self.now, 11, "startup must be bounded")

    @contextlib.contextmanager
    def child(self, argv):
        self.assertEqual(argv, [service.p.RTC])
        self.launched += 1
        try:
            yield self.proc
        finally:
            self.closed += 1

    def scan(self):
        return self.after_launch() if self.launched else {}

    def test_late_firmware_listener_replaces_only_our_fallback(self):
        with service.viewer(self.api) as active:
            self.assertEqual(active, self.stock)
            self.assertEqual((self.launched, self.closed), (1, 1))
            self.api.guard.assert_called()
            self.api.check_listeners.assert_any_call(self.both, allow_viewers=True)
            self.api.check_listeners.assert_called_with(self.stock, allow_viewers=True)
        self.assertEqual(self.closed, 1)

    def test_retry_rechecks_viewers_during_firmware_race(self):
        with service.viewer(self.api, retry=True) as active:
            self.assertEqual(active, self.stock)
            self.api.guard.assert_called_once_with(require_idle=False)
            self.assertTrue(all(c.kwargs["allow_viewers"] for c in self.api.check_listeners.call_args_list))
            self.assertEqual((self.launched, self.closed), (1, 1))

    def test_fallback_alone_stays_open_until_capture_finishes(self):
        self.after_launch = lambda: {31: 101}
        with service.viewer(self.api) as active:
            self.assertEqual(active, {31: 101})
            self.assertEqual(self.closed, 0)
        self.assertEqual(self.closed, 1)

    def test_late_duplicate_after_first_single_scan(self):
        snapshots = iter([{31: 101}, self.both])
        self.after_launch = lambda: self.stock if self.closed else next(snapshots, self.both)
        with service.viewer(self.api) as active:
            self.assertEqual(active, self.stock)
            self.assertEqual(self.closed, 1)

    def test_two_foreign_processes_are_never_adopted(self):
        self.api.rtc_processes.side_effect = lambda: self.both
        with self.assertRaisesRegex(RuntimeError, "Multiple WebRTC"), service.viewer(self.api):
            self.fail("adopted an ambiguous listener")
        self.assertEqual(self.launched, 0)

    def test_reject_changed_survivor_even_if_pid_matches(self):
        self.after_launch = lambda: {30: 105} if self.closed else self.both
        with self.assertRaisesRegex(RuntimeError, "changed"), service.viewer(self.api):
            self.fail("adopted a replacement listener")

    def test_refuse_exited_child_busy_viewer_or_changed_identity(self):
        for case in ("exited", "busy", "changed", "not idle"):
            with self.subTest(case=case):
                self.now = self.launched = self.closed = 0
                self.proc.poll.return_value = 1 if case == "exited" else None
                self.api.check_listeners.side_effect = RuntimeError("busy") if case == "busy" else None
                self.api.guard.side_effect = RuntimeError("not idle") if case == "not idle" else None
                snapshots = iter([self.both])
                self.after_launch = lambda: next(snapshots, {30: 102, 31: 101}) if case == "changed" else self.both
                with self.assertRaises(RuntimeError), service.viewer(self.api):
                    self.fail("accepted an unverified listener")
                self.assertEqual((self.launched, self.closed), (1, 1))


class BootConnections(unittest.TestCase):
    """Exercise the boot path through USB handoff with simulated stock processes."""
    def setUp(self):
        stack = contextlib.ExitStack()
        self.addCleanup(stack.close)
        use = stack.enter_context
        root = Path(use(tempfile.TemporaryDirectory()))
        self.net = root / "net"
        self.net.mkdir()
        for pid in (15, 30):
            fds = root / str(pid) / "fd"
            fds.mkdir(parents=True)
            for inode in ("101", "102", "103", "104"):
                (fds / inode).touch()
        self.listener = "header\n0: 00000000:1F40 peer 0A q t r u m 101\n"
        self.tcp = "1: 00000000:1F40 peer 01 q t r u m 102\n"
        (self.net / "tcp").write_text(self.listener + self.tcp)
        (self.net / "udp6").write_text("header\n2: local peer 07 q t r u m 103\n")
        use(patch.object(api, "Path", lambda path: root / Path(path).relative_to("/proc")))
        use(patch.object(api.os, "readlink", lambda path: "socket:[%s]" % path.name))
        self.info = dict(klippy_state="ready", warnings=[], failed_components=[], websocket_count=1)
        self.motor = Mock(return_value=True)
        def response(url, timeout):
            if url.endswith("webhooks=state&motor_control=motor_ready"):
                status = dict(webhooks=dict(state=self.info["klippy_state"]),
                              motor_control=dict(motor_ready=self.motor()))
                return io.BytesIO(json.dumps({"result": {"status": status}}).encode())
            self.assertTrue(url.endswith("/server/info"))
            return io.BytesIO(json.dumps({"result": self.info}).encode())
        self.idle = Mock()
        tasks = (Path("12"), Path("15"))
        self.tracked_release = api.tracked_release
        self.released = Mock(return_value=contextlib.nullcontext())
        self.sample = Mock()
        use(patch.multiple(api, PENDING=root/"pending", unique_stock=Mock(),
                           tracked_release=self.released, rtc_processes=lambda: {30: 55},
                           sample=self.sample))
        use(patch.multiple(api.p, STOP=False, urlopen=response, idle=self.idle, UVC=root,
                           check=Mock(return_value=(2, tasks, 26, {})), stock=lambda: tasks,
                           identify=lambda: 2, wait_removed=Mock(), negotiate=lambda *a: (1/15, 5120)))
        use(patch.object(api.os, "pidfd_open", lambda pid: os.open(os.devnull, os.O_RDONLY), create=True))
        use(patch.object(api.signal, "pidfd_send_signal", Mock(), create=True))
        use(patch.object(service.signal, "SIGHUP", 1, create=True))
        use(patch.object(service.signal, "signal"))
        use(patch.dict(sys.modules, {"fcntl": Mock(LOCK_EX=2, LOCK_NB=4)}))
        use(patch.multiple(service, LOCK=root/"lock", HEALTH=root/"health", FAILURE=root/"error",
                           SAVE_LOCK=root/"save.lock", SAVE_ARMED=root/"armed", SAVE_WAIT=root/"wait",
                           CODE_RESTART=root/"restart-required",
                           firmware=Mock(), adapter_check=Mock(),
                           camera=Mock(return_value=contextlib.nullcontext((Mock(), Mock())))))
        use(patch.object(service.tempfile, "TemporaryDirectory", return_value=contextlib.nullcontext(str(root))))
        use(patch.object(service, "open", lambda *a, **kw: (root/"usb").open("w+b"), create=True))
        self.clock = use(patch.object(service, "time"))
        self.clock.monotonic.side_effect = range(0, 200)

    def test_boot_with_dashboard_and_stream_reaches_frame_delivery(self):
        with patch.object(sys, "argv", ["camera", "run", "boot"]):
            service.action("run", api)
        self.released.assert_called_once_with(2)
        self.assertEqual(self.idle.call_count, 4)
        self.sample.assert_called_once()
        self.assertTrue(self.sample.call_args.kwargs["continuous"])

    def test_dashboard_only_reconnects_before_klipper_ready(self):
        (self.net / "tcp").write_text(self.listener)
        (self.net / "udp6").write_text("header\n")
        self.info.update(klippy_state="startup", components=["filament_manager"])
        self.clock.sleep.side_effect = lambda elapsed: self.info.update(klippy_state="ready")
        service.run(api, True)
        self.clock.sleep.assert_any_call(3)
        self.sample.assert_called_once()

    def test_live_stream_without_dashboard(self):
        self.info["websocket_count"] = 0
        service.run(api, True)
        self.sample.assert_called_once()

    def test_timing_retry_with_print_dashboard_and_viewer_does_not_wait_for_idle(self):
        def capture(*args, **kwargs):
            if self.sample.call_count == 1:
                self.idle.side_effect = RuntimeError("printing")
                raise api.TimingError("late frame")

        self.sample.side_effect = capture
        with patch.object(api.p, "uvc_counts", side_effect=[(10, 0), (40, 0)]):
            service.run(api, True)
        self.assertEqual(self.sample.call_count, 2)
        self.assertEqual(self.released.call_count, 2)
        self.assertEqual(self.idle.call_count, 4)
        api.p.check.assert_called_with(require_idle=False)
        self.assertIn("late frame", service.FAILURE.read_text())

    def test_camera_exit_retries_once_after_stock_frames_are_verified(self):
        cam = Mock()
        cam.poll.return_value = 1
        service.camera.return_value = contextlib.nullcontext((cam, Mock(count=185)))
        self.sample.side_effect = [BrokenPipeError("camera exited"), None]
        with patch.object(api, "verify_stock") as verified:
            service.run(api, True)
        verified.assert_called_once_with(allow_viewers=True)
        self.assertEqual(self.sample.call_count, 2)

    def test_restart_needs_both_klipper_and_motors(self):
        for state, motor, expected in (("shutdown", True, False), ("ready", False, False),
                                       ("ready", "false", False), ("ready", True, True)):
            with self.subTest(state=state, motor=motor):
                self.info["klippy_state"] = state
                self.motor.return_value = motor
                self.assertIs(service.restart_ready(), expected)

    def test_two_protected_saves_with_rehoming_and_viewer(self):
        root = self.net.parent
        (root/"driver").touch()
        self.motor.side_effect = [OSError(), False, True, False, True, True, True] * 2
        def capture(*args, **kwargs):
            if self.sample.call_count <= 2:
                service.SAVE_LOCK.mkdir()
                service.SAVE_ARMED.touch()
                self.info["klippy_state"] = "shutdown"
                self.idle.side_effect = RuntimeError("homing or printing")
                raise api.TimingError("queued frames during save")

        def advance(seconds):
            if not service.SAVE_WAIT.exists():
                return
            self.assertEqual(seconds, 2)
            self.assertTrue(api.PENDING.exists())
            if service.SAVE_ARMED.exists():
                self.info["klippy_state"] = "ready"
                service.SAVE_ARMED.unlink()
            elif service.SAVE_LOCK.exists():
                # Even an intermediate ready host must not cause a handoff.
                self.assertEqual(self.motor.call_count, 7 * (self.sample.call_count - 1))
                service.SAVE_LOCK.rmdir()

        self.clock.sleep.side_effect = advance
        self.sample.side_effect = capture
        with patch.multiple(api, tracked_release=self.tracked_release,
                            protected_release=lambda d: contextlib.nullcontext([d]),
                            rtc_processes=lambda: {15: 1}), patch.object(api.time, "sleep"), \
             patch.multiple(api.p, CONTROL=root, uvc_counts=Mock(side_effect=[(1, 0), (31, 0)] * 2)):
            service.run(api, True)
        self.assertEqual(self.sample.call_count, 3)
        self.assertEqual(self.motor.call_count, 14)
        self.assertEqual(self.idle.call_count, 4)
        self.assertFalse(api.PENDING.exists() or service.SAVE_WAIT.exists())
        self.assertIn("queued frames during save", service.FAILURE.read_text())

    def test_installer_restart_after_ordinary_retry_with_replacement_listener(self):
        # RC1 timing, with viewers on both the replacement and the managed
        # listener. Neither connection should block automatic recovery.
        root = self.net.parent
        cam, rtc = root/"12", root/"15"
        cam.mkdir()
        extra = root/"19691"
        (extra/"fd").mkdir(parents=True)
        (extra/"fd"/"104").touch()
        (extra/"fd"/"105").touch()
        (rtc/"fd"/"104").unlink()
        for task, tick in ((cam, 4990415), (rtc, 4990533), (extra, 4990209)):
            (task/"stat").write_text("0 (name) S 1 " + "0 "*17 + str(tick))
            (task/"cmdline").write_bytes(os.fsencode(api.p.RTC) + b"\0")
        active = {15: 1}
        tcp = self.net/"tcp"
        viewer = self.listener + self.tcp
        duplicate = ("4: 00000000:1F40 peer 0A q t r u m 104\n"
                     "5: 00000000:1F40 peer 01 q t r u m 105\n")

        @contextlib.contextmanager
        def release(device):
            active.clear()
            active[30] = 55
            tcp.write_text(viewer)
            try:
                yield [device]
            finally:
                active.pop(30, None)
                active[15] = 4990533
                tcp.write_text(viewer + (duplicate if 19691 in active else ""))

        def capture(*args, **kwargs):
            if self.sample.call_count == 1:
                raise api.TimingError("ordinary late frame")
            if self.sample.call_count == 2:
                service.CODE_RESTART.write_bytes(b"")
                self.info["klippy_state"] = "startup"
                active.clear()
                active[19691] = 4990209
                raise api.TimingError("three queued frames during host restart")

        def advance(seconds):
            if service.SAVE_WAIT.exists() and service.CODE_RESTART.exists():
                self.assertEqual(active, {19691: 4990209, 15: 4990533})
                self.assertTrue(api.PENDING.exists())
                if self.info["klippy_state"] == "startup":
                    self.info["klippy_state"] = "ready"
                else:
                    # Intermediate ready host before the protected reset.
                    self.assertEqual(self.motor.call_count, 1)
                    service.CODE_RESTART.unlink()

        def retire(fd, sig):
            if sig == 0:  # preflight checks pidfd support
                return
            self.assertEqual((fd, sig), (19691, api.signal.SIGTERM))
            self.assertFalse(service.CODE_RESTART.exists())
            self.assertEqual(self.motor.call_count, 5)
            del active[fd]

        self.sample.side_effect = capture
        self.clock.sleep.side_effect = advance
        self.motor.side_effect = [True, False, True, True, True]
        times = [48830.35, 48831., 49901.78, 49902.35, 50032.]
        with patch.multiple(api, tracked_release=self.tracked_release, protected_release=release,
                            boot_time=Mock(side_effect=times), rtc_processes=lambda: active.copy()), \
             patch.multiple(api.p, CONTROL=root, camera_compatibility=Mock(), stock=lambda: (cam, rtc),
                            check=Mock(return_value=(2, (cam, rtc), 26, {})),
                            uvc_counts=Mock(side_effect=[(1, 0), (31, 0)] * 2)), \
             patch.object(api.os, "sysconf", create=True, return_value=100), \
             patch.object(api.os, "pidfd_open", lambda pid: pid), patch.object(api.os, "close"), \
             patch.object(api.signal, "pidfd_send_signal", side_effect=retire) as send, \
             patch.object(api.select, "select", return_value=([19691], [], [])), \
             patch.object(api.time, "sleep"):
            service.run(api, True)
        send.assert_any_call(19691, api.signal.SIGTERM)
        self.assertEqual(self.sample.call_count, 3)
        self.assertFalse(api.PENDING.exists() or service.SAVE_WAIT.exists())

    def test_restart_timeout_never_disconnects_viewers_or_clears_duplicate_receipt(self):
        root = self.net.parent
        service.CODE_RESTART.touch()
        failure = api.TimingError("late")
        failure.pacing_listener = {30: 55}
        with patch.multiple(api, protected_release=lambda d: contextlib.nullcontext([d]),
                            boot_time=lambda: 10., reconcile=Mock(),
                            unique_stock=Mock(side_effect=RuntimeError("two listeners"))), \
             patch.object(api.p, "CONTROL", root), patch.object(service, "SAVE_TIMEOUT", 5):
            with self.assertRaisesRegex(RuntimeError, "two listeners"), self.tracked_release(2):
                raise failure
            api.reconcile.assert_not_called()
            api.signal.pidfd_send_signal.assert_not_called()
            self.assertEqual(json.loads(api.PENDING.read_text()), [2, 30, 55])
            self.assertFalse(service.SAVE_WAIT.exists())

    def test_save_timeout_stop_and_failed_rebind_do_not_restart(self):
        root = self.net.parent
        (root/"driver").touch()
        service.SAVE_LOCK.mkdir()
        service.SAVE_ARMED.touch()
        for case in ("timeout", "stop", "unverified", "device error"):
            with self.subTest(case=case), contextlib.ExitStack() as stack:
                api.p.STOP = False
                api.PENDING.unlink(missing_ok=True)
                self.sample.reset_mock()
                self.sample.side_effect = (RuntimeError(case) if case == "device error"
                                           else api.TimingError("late"))
                def advance(seconds):
                    if service.SAVE_WAIT.exists() and case == "stop":
                        api.p.STOP = True
                self.clock.sleep.side_effect = advance
                stack.enter_context(patch.object(service, "SAVE_TIMEOUT", 6))
                stack.enter_context(patch.object(api.p, "CONTROL", root))
                stack.enter_context(patch.multiple(api, tracked_release=self.tracked_release,
                    protected_release=lambda d: contextlib.nullcontext([] if case == "unverified" else [d]),
                    rtc_processes=lambda: {15: 1}, verify_stock=Mock()))
                message = dict(timeout="Timed out", stop="Cancelled", unverified="unverified")
                with self.assertRaisesRegex(RuntimeError, message.get(case, case)):
                    service.run(api, True)
                self.assertEqual(self.sample.call_count, 1)
                self.assertEqual(api.PENDING.exists(), case == "unverified")
                self.assertFalse(service.SAVE_WAIT.exists())
                api.verify_stock.assert_not_called()
                self.motor.assert_not_called()

    def test_manual_stream_timing_fault_with_viewer_on_surviving_listener(self):
        # Exercise the real release, reconciliation, verification and retry.
        # The original listener survives rebind with an active viewer. Stock
        # starts a separate managed process with a different TCP 8000 socket.
        root = self.net.parent
        (root/"15"/"fd"/"102").unlink()
        (root/"15"/"fd"/"104").unlink()
        (root/"30"/"fd"/"101").unlink()
        (root/"30"/"cmdline").write_bytes(os.fsencode(api.p.RTC) + b"\0")
        (self.net/"udp6").write_text("header\n")
        other = "4: 00000000:1F40 peer 0A q t r u m 104\n"
        tcp = self.net/"tcp"
        for case in ("viewer", "timeout", "save", "changed", "missing port", "device", "cancelled"):
            with self.subTest(case=case), contextlib.ExitStack() as stack:
                use = stack.enter_context
                tcp.write_text(self.listener)
                api.PENDING.unlink(missing_ok=True)
                self.sample.reset_mock()
                self.idle.side_effect = None
                api.p.STOP = False
                active = {15: 1}
                signals = []

                @contextlib.contextmanager
                def release(device):
                    active.clear()
                    active[30] = 55
                    tcp.write_text("header\n" + other)
                    try:
                        yield [device]
                    finally:
                        active[15] = 80
                        tcp.write_text(self.listener + ("" if case == "missing port" else other) + self.tcp)

                def capture(*args, **kwargs):
                    if case == "timeout" and self.sample.call_count == 2:
                        raise api.FrameTimeout("Camera stopped producing frames")
                    if self.sample.call_count == 1:
                        self.idle.side_effect = RuntimeError("printing")
                        if case == "save":
                            service.SAVE_LOCK.mkdir()
                            service.SAVE_ARMED.write_bytes(b"")
                            self.info["klippy_state"] = "startup"
                        if case == "changed":
                            active[30] += 1
                        if case == "device":
                            raise RuntimeError("device error")
                        if case == "cancelled":
                            api.p.STOP = True
                        raise api.TimingError("late frame")
                    active.clear()

                def send(pid, sig):
                    if sig:
                        signals.append((pid, sig))
                        del active[pid]

                self.sample.side_effect = capture
                use(patch.multiple(api, tracked_release=self.tracked_release,
                                   protected_release=release, boot_time=lambda: 10.,
                                   rtc_processes=lambda: active.copy()))
                use(patch.multiple(api.p, CONTROL=root, uvc_counts=Mock(side_effect=[(10, 0), (40, 0)]*2)))
                use(patch.object(api.os, "pidfd_open", lambda pid: pid))
                use(patch.object(api.os, "close"))
                use(patch.object(api.signal, "pidfd_send_signal", send))
                use(patch.object(api.select, "select", return_value=([30], [], [])))
                use(patch.object(api.time, "sleep"))
                def complete_restart(seconds):
                    if service.SAVE_ARMED.exists():
                        self.assertEqual(signals, [])
                        self.assertIn(15, active)
                        self.info["klippy_state"] = "ready"
                        service.SAVE_ARMED.unlink()
                        service.SAVE_LOCK.rmdir()
                self.clock.sleep.side_effect = complete_restart
                if case in ("viewer", "save", "timeout"):
                    service.run(api, False)
                    retries = 2 if case == "timeout" else 1
                    self.assertEqual(signals, [(30, api.signal.SIGTERM)]*retries)
                    self.assertEqual(self.sample.call_count, 1+retries)
                    self.assertFalse(api.PENDING.exists())
                else:
                    with self.assertRaises(RuntimeError):
                        service.run(api, False)
                    self.assertEqual(signals, [])
                    self.assertEqual(self.sample.call_count, 1)
                    self.assertTrue(api.PENDING.exists())

    def test_frame_timeout_allows_only_one_extra_restart_and_no_activation_loop(self):
        for delivered, attempts in [(0, 1), (59, 1), (60, 3)]:
            with self.subTest(delivered=delivered), patch.object(api, "verify_stock") as verify:
                self.sample.reset_mock()
                first = api.FrameTimeout("first")
                first.delivered = delivered
                self.sample.side_effect = [first, api.FrameTimeout("second"), api.FrameTimeout("third")]
                with self.assertRaises(api.FrameTimeout):
                    service.run(api, True)
                self.assertEqual(self.sample.call_count, attempts)
                self.assertEqual(verify.call_count, attempts-1)

    def test_ordinary_retry_rearms_only_after_sustained_delivery(self):
        later = api.TimingError("another isolated timing error")
        later.delivered = 900
        burst = api.TimingError("rapid recurrence")
        burst.delivered = 899
        self.sample.side_effect = [api.TimingError("first fault"), later, burst]
        with patch.object(api, "verify_stock") as verify, self.assertRaisesRegex(
                api.TimingError, "rapid recurrence"):
            service.run(api, True)
        self.assertEqual(verify.call_count, 2)
        self.assertEqual(self.sample.call_count, 3)

    def test_retry_is_bounded_and_requires_verified_recovery(self):
        for case in ("twice", "stopped", "pending", "verification", "device", "unhealthy"):
            with self.subTest(case=case), patch.object(api, "verify_stock") as verify:
                api.PENDING.unlink(missing_ok=True)
                api.p.STOP = False
                self.info["warnings"] = []
                self.sample.reset_mock()
                def fail(*args, **kwargs):
                    if case == "stopped":
                        api.p.STOP = True
                    if case == "pending":
                        api.PENDING.touch()
                    if case == "unhealthy":
                        self.info["warnings"] = ["failed"]
                    if case == "device":
                        raise RuntimeError("UVC device error")
                    raise api.TimingError("frame gap")
                self.sample.side_effect = fail
                if case == "verification":
                    verify.side_effect = RuntimeError("stock frames stalled")
                with self.assertRaises(RuntimeError):
                    service.run(api, True)
                self.assertEqual(self.sample.call_count, 2 if case == "twice" else 1)
                if case in ("twice", "verification"):
                    verify.assert_called_once_with(allow_viewers=True)
                else:
                    verify.assert_not_called()

    def test_boot_accepts_additional_tcp_listeners_only_alongside_port_8000(self):
        # Observed on RC1 alongside TCP 8000, with a single WebRTC process.
        extra = "2: 0100007F:%04X peer 0A q t r u m 104\n" % 47875
        (self.net / "tcp").write_text(self.listener + extra)
        (self.net / "tcp6").write_text("header\n3: %032X:%04X peer 0A q t r u m 103\n" % (1, 38219))
        (self.net / "udp6").write_text("header\n")
        service.run(api, True)
        self.released.assert_called_once_with(2)
        self.sample.assert_called_once()
        with self.assertRaisesRegex(RuntimeError, "Close all camera viewers"):
            api.check_listeners([15])
        (self.net / "tcp").write_text("header\n" + extra + self.tcp)
        with self.assertRaisesRegex(RuntimeError, r"8000.*38219, 47875"):
            api.check_listeners([15], allow_viewers=True)

    def test_manual_activation_and_removal_allow_multiple_viewers_but_require_idle(self):
        (self.net / "tcp").write_text(self.listener + self.tcp +
                                    "2: 00000000:1F40 peer 01 q t r u m 104\n")
        self.idle.side_effect = RuntimeError("printing")
        with self.assertRaisesRegex(RuntimeError, "printing"):
            service.run(api, False)
        with self.assertRaisesRegex(RuntimeError, "printing"):
            service.action("safe-stop", api)
        self.idle.side_effect = None
        service.action("safe-stop", api)
        self.released.assert_not_called()
        service.action("validate", api)
        service.run(api, False)
        self.sample.assert_called_once()
        api.p.wait_removed.assert_called_once()

    def test_rc1_resume_with_viewers_on_both_listeners_and_pending_receipt(self):
        # RC1 after a failed retry. The receipt predates the stock listener.
        root = self.net.parent
        stale, stock = 20826, 21008
        for pid, inodes in ((stale, (104, 105, 106)), (stock, (101, 102, 103))):
            folder = root / str(pid)
            (folder / "fd").mkdir(parents=True)
            for inode in inodes:
                (folder / "fd" / str(inode)).touch()
            (folder / "cmdline").write_bytes(os.fsencode(api.p.RTC) + b"\0")
        (self.net / "tcp").write_text(self.listener + self.tcp +
            "4: 00000000:1F40 peer 0A q t r u m 104\n"
            "5: 00000000:1F40 peer 01 q t r u m 105\n"
            "6: 00000000:1F40 peer 01 q t r u m 106\n")
        active = {stale: 127073, stock: 127563}
        api.PENDING.write_text("[2, 20826, 127073]")
        def retire(fd, sig):
            self.assertEqual((fd, sig), (stale, api.signal.SIGTERM))
            del active[fd]
        with patch.object(sys, "argv", ["camera", "resume"]), \
                patch.multiple(api.p, check_model=Mock(), camera_compatibility=Mock(),
                               stock=lambda: (root/"20995", root/str(stock)), restore=Mock(),
                               uvc_counts=Mock(side_effect=[(1, 0), (31, 0)])), \
                patch.object(api, "rtc_processes", lambda: active.copy()), \
                patch.object(api.os, "pidfd_open", lambda pid: pid), patch.object(api.os, "close"), \
                patch.object(api.signal, "pidfd_send_signal", side_effect=retire) as send, \
                patch.object(api.select, "select", return_value=([stale], [], [])), \
                patch.object(api.time, "sleep"):
            self.idle.side_effect = RuntimeError("printing")
            with self.assertRaisesRegex(RuntimeError, "printing"):
                api.main()
            api.p.restore.assert_not_called()
            self.idle.side_effect = None
            active[stale] += 1
            with self.assertRaisesRegex(RuntimeError, "identity changed"):
                api.main()
            active[stale] -= 1
            active[31000] = 127600
            with self.assertRaisesRegex(RuntimeError, "ownership"):
                api.main()
            del active[31000]
            send.assert_not_called()
            self.assertTrue(api.PENDING.exists())
            api.main()
            self.assertFalse(api.PENDING.exists())
            send.assert_called_once_with(stale, api.signal.SIGTERM)
            self.assertEqual(active, {stock: 127563})
            self.assertEqual(api.p.uvc_counts.call_count, 2)

    def test_only_retained_listener_can_have_a_viewer_during_cleanup(self):
        fds = self.net.parent / "30" / "fd"
        for inode in ("101", "102", "103"):
            (fds / inode).unlink()
        (self.net.parent / "15" / "fd" / "104").unlink()
        other = "4: 00000000:1F40 peer 0A q t r u m 104\n"
        (self.net / "tcp").write_text(self.listener + other + self.tcp)
        api.check_listeners([15, 30], retained=15)
        with self.assertRaisesRegex(RuntimeError, "Close all camera viewers"):
            api.check_listeners([15, 30], retained=30)
        (self.net / "tcp").write_text(self.listener + other)
        with self.assertRaisesRegex(RuntimeError, "Close all camera viewers"):
            api.check_listeners([15, 30], retained=30)

    def test_boot_still_requires_one_distinct_listener_per_process(self):
        for invalid in (self.tcp, self.listener.replace("1F40", "1F41"),
                        self.listener + self.listener.splitlines(True)[1].replace("101", "104")):
            (self.net / "tcp").write_text(invalid)
            with self.assertRaisesRegex(RuntimeError, "Unexpected WebRTC"):
                api.check_listeners([15], allow_viewers=True)
        (self.net / "tcp").write_text(self.listener)
        with self.assertRaisesRegex(RuntimeError, "Unexpected WebRTC"):
            api.check_listeners([15, 30], allow_viewers=True)

    def test_boot_cannot_bypass_health_or_idle_checks(self):
        for key, value in (("klippy_state", "startup"), ("warnings", ["warning"]),
                           ("failed_components", ["failed"])):
            with self.subTest(key=key), patch.dict(self.info, {key: value}):
                self.clock.monotonic.side_effect = [0, 151]
                with self.assertRaisesRegex(RuntimeError, "Klipper|Moonraker"):
                    service.run(api, True)
        self.idle.side_effect = [None, RuntimeError("printer busy")]
        self.clock.monotonic.side_effect = [0]
        with self.assertRaisesRegex(RuntimeError, "printer busy"):
            service.run(api, True)
        self.released.assert_not_called()

    def test_healthy_boot_diagnostic_skips_stock_checks(self):
        out = io.StringIO()
        with patch.object(sys, "argv", ["camera", "diagnose"]), patch.object(api.p, "check_model"), \
                patch.object(service, "health", return_value=dict(rtc=30, camera=16, frames=345)), \
                patch.object(api.p, "stock") as stock, contextlib.redirect_stdout(out):
            api.main()
            stock.assert_not_called()
            self.assertIn("frames delivered 345", out.getvalue())
            self.assertNotIn("blocked", out.getvalue())


class ContinuousTests(unittest.TestCase):
    def test_two_hours_of_pacing_with_pts_wrap_and_clock_skew(self):
        stream = api.Stream(5120, 1/15, lambda data: None, continuous=True)
        # Simulate a small sensor clock difference and a pending-header check.
        for i in range(15*7200):
            now = 10 + i/15
            buf = struct.pack("<BBI", 6, 6 | i%2, (i*66666) & 0xffffffff) + b"\x00\x00\x01\x65"
            delay = stream.feed(buf+b"\0", len(buf), now)
            if stream.counts.check_queue:
                delay = stream.feed(b"\x02\x00\0", 2, now)
            self.assertGreater(delay, 0)
        self.assertEqual(stream.delivered, 108000)
        self.assertEqual(stream.counts.checks, 108000)
        for history in (stream.counts.fids, stream.counts.pts, stream.counts.times):
            self.assertLessEqual(len(history), 2)

    def test_bounded_slots_and_acknowledgement(self):
        a, b = socket.socketpair()
        with a, b, patch.object(os, "pwrite", create=True, return_value=4) as write:
            consumer = service.Consumer(a, 7)
            for slot in [0, 1, 2, 0]:
                b.sendall(service.WORD.pack(slot))
                consumer.deliver(b"test")
                write.assert_called_with(7, b"test", slot * service.SLOT)
                self.assertEqual(b.recv(4), service.WORD.pack(4))
            b.sendall(service.WORD.pack(3))
            with self.assertRaisesRegex(RuntimeError, "slot"):
                consumer.deliver(b"data")
            self.assertEqual(consumer.count, 4)
            b.close()
            with self.assertRaisesRegex(RuntimeError, "disconnected"):
                consumer.request()

    def test_status_scan_does_not_block_capture_and_is_bounded(self):
        started = threading.Event()
        finish = threading.Event()
        exited = threading.Event()
        events = []
        def check(event):
            events.append(event)
            started.set()
            finish.wait(2)
            exited.set()
        stream = api.Stream(5120, 1/15, lambda record: None, continuous=True)
        with service.health_worker(check) as report:
            try:
                stream.delivered = 15
                stream.confirmed_pairs = 3
                stream.late_idle_pairs = 1
                stream.confirmed_triples = 2
                stream.resyncs = 4
                stream.counts.extra_frames = 7
                stream.peak_queue = 2
                report(stream)
                self.assertTrue(started.wait(1))
                stream.delivered = 30
                report(stream)
                self.assertFalse(exited.is_set())
                with self.assertRaisesRegex(RuntimeError, "stalled"):
                    report(stream)
            finally:
                finish.set()
        self.assertTrue(exited.is_set())
        self.assertEqual(events[0]["frames"], 15)
        self.assertEqual(events[0]["reader"], "hybrid")
        self.assertEqual(events[0]["usb_buffer"], "mapped")
        self.assertEqual(events[0]["confirmed_pairs"], 3)
        self.assertEqual(events[0]["late_idle_pairs"], 1)
        self.assertEqual(events[0]["confirmed_triples"], 2)
        self.assertEqual(events[0]["resyncs"], 4)
        self.assertEqual(events[0]["extra_frames"], 7)
        self.assertEqual(events[0]["peak_queue"], 2)
        self.assertNotIn("cadence_empty", events[0])
        self.assertIn("max_gap_ms", events[0])
        self.assertNotIn("frame", events[0])

    def test_hybrid_reader_identified_in_performance_and_diagnostics(self):
        first = dict(at=10, since=0, frames=150)
        last = dict(at=15, since=0, frames=225, rtc=30, camera=16,
                    reader="hybrid", usb_buffer="mapped", extra_frames=9, peak_queue=3,
                    confirmed_pairs=3, late_idle_pairs=1, confirmed_triples=1, resyncs=2)
        output = io.StringIO()
        with patch.object(service, "health", side_effect=[first, last, last]), \
                patch.object(service.p, "system"), patch.object(service.p, "resources"), \
                patch.object(service.time, "sleep"), patch.object(api.p, "check_model"), \
                patch.object(sys, "argv", ["camera", "diagnose"]), \
                patch.object(api, "rtc_processes", return_value={30: 10}), \
                contextlib.redirect_stdout(output):
            service.action("live", api)
            api.main()
        self.assertIn("Reusing one mapped USB buffer", output.getvalue())
        self.assertIn("Hybrid pacing, 2 ms polling", output.getvalue())
        self.assertIn("Extra frames read: 9, peak queued: 3", output.getvalue())
        self.assertEqual(output.getvalue().count("Pairs confirmed late: 1, confirmed triples: 1"), 2)
        self.assertEqual(output.getvalue().count("In-place pacing recoveries: 2"), 2)
        self.assertIn("Hybrid pacing active. Confirmed queued pairs: 3", output.getvalue())
        self.assertNotIn("Cadence adjustments", output.getvalue())

    def test_live_reports_cadence_only_for_updated_worker(self):
        first = dict(at=10, since=0, frames=150)
        last = dict(at=15, since=0, frames=225)
        for updated in (False, True):
            if updated:
                last.update(cadence_empty=7, cadence_lag=3, max_read_lag_ms=17.4, peak_queue=1)
                last.update(early_reads=5, paired_gaps=2, confirmed_pairs=3)
            output = io.StringIO()
            with patch.object(service, "health", side_effect=[first, last]), \
                    patch.object(service.p, "system"), patch.object(service.p, "resources"), \
                    patch.object(service.time, "sleep"), contextlib.redirect_stdout(output):
                service.action("live", api)
            self.assertIn("Paced 15.00 fps", output.getvalue())
            self.assertEqual("Cadence adjustments" in output.getvalue(), updated)
            self.assertEqual("confirmed by an idle header: 3" in output.getvalue(), updated)
            self.assertNotIn("confirmed triples", output.getvalue())
            if updated:
                self.assertIn("7 after empty reads, 3 after sustained delay", output.getvalue())
                self.assertIn("17.4 ms, peak extra frames queued 1", output.getvalue())
                self.assertIn("Early queue reads: 5, paired gaps with idle responses: 2", output.getvalue())

    def test_viewer_reuses_single_listener_and_rejects_duplicate(self):
        with patch.object(service, "child") as create, patch.object(api, "check_listeners"), \
                patch.object(api, "rtc_processes", return_value={30: 10}) as tasks:
            with service.viewer(api) as active:
                self.assertEqual(active, {30: 10})
            tasks.return_value = {30: 10, 31: 11}
            with self.assertRaisesRegex(RuntimeError, "Multiple"), service.viewer(api):
                pass
            create.assert_not_called()

    def test_fault_closes_resources_before_restore(self):
        events = []

        @contextlib.contextmanager
        def release(device):
            try:
                yield
            finally:
                events.append("restore")

        with tempfile.TemporaryDirectory() as tmp, contextlib.ExitStack() as stack:
            root = Path(tmp)
            tasks = (Path("12"), Path("15"))
            stack.enter_context(patch.dict(sys.modules, {"fcntl": Mock(LOCK_EX=2, LOCK_NB=4)}))
            stack.enter_context(patch.multiple(api, preflight=Mock(return_value=(2, tasks, 26, {})),
                                guard=Mock(), tracked_release=release, check_listeners=Mock()))
            stack.enter_context(patch.multiple(service, LOCK=root/"lock", HEALTH=root/"health", FAILURE=root/"error",
                                SAVE_WAIT=root/"wait",
                                firmware=Mock(), capture=Mock(side_effect=RuntimeError("lost frames"))))
            stack.enter_context(patch.multiple(api.p, stock=lambda: tasks, identify=lambda: 2,
                                UVC=root, wait_removed=lambda _: events.append("unbound")))
            stack.enter_context(patch.object(service.signal, "SIGHUP", 1, create=True))
            stack.enter_context(patch.object(service.signal, "signal"))
            stack.enter_context(patch.object(service, "adapter_check"))
            stack.enter_context(patch.object(service.tempfile, "TemporaryDirectory",
                                             return_value=contextlib.nullcontext(tmp)))
            with self.assertRaisesRegex(RuntimeError, "lost frames"):
                service.run(api, False)
            self.assertEqual(events, ["unbound", "restore"])
            self.assertFalse(service.HEALTH.exists())
            self.assertIn("lost frames", service.FAILURE.read_text())

    def test_native_check_isolated_and_reports_exit_reason(self):
        compile(service.PROBE, "probe", "exec")
        with tempfile.TemporaryDirectory() as tmp, patch.multiple(service.socket, AF_UNIX=1, SOCK_SEQPACKET=5, create=True), \
                patch.object(service.socket, "socketpair") as pair, patch.object(service.subprocess, "run") as run:
            from unittest.mock import MagicMock
            parent, peer = MagicMock(), MagicMock()
            pair.return_value = parent, peer
            parent.recv.return_value = service.WORD.pack(0)
            peer.fileno.return_value = 42
            for i, (code, message) in enumerate([(0, None), (112, "frame file"), (-11, "exited -11"),
                                                   (1, "bad format"), (0, "Missing adapter")]):
                work = Path(tmp)/str(i)
                work.mkdir()
                run.return_value = Mock(returncode=code, stderr=b"bad format")
                if i == 4:
                    parent.recv.return_value = b""
                with self.assertRaisesRegex(RuntimeError, message) if message else contextlib.nullcontext():
                    service.adapter_check(work, work/"capture.so")
                self.assertEqual(run.call_args.args[0][:3], [sys.executable, "-I", "-B"])
                self.assertEqual(run.call_args.kwargs["pass_fds"][1], 42)
                self.assertEqual((work/"probe").stat().st_size, 3*service.SLOT)

    def test_failed_self_test_never_releases_stock_camera(self):
        with tempfile.TemporaryDirectory() as tmp, contextlib.ExitStack() as stack:
            root = Path(tmp)
            stack.enter_context(patch.dict(sys.modules, {"fcntl": Mock(LOCK_EX=2, LOCK_NB=4)}))
            stack.enter_context(patch.multiple(service, LOCK=root/"lock", FAILURE=root/"error",
                                SAVE_WAIT=root/"wait",
                                firmware=Mock(), adapter_check=Mock(side_effect=RuntimeError("ABI mismatch"))))
            stack.enter_context(patch.object(service.signal, "SIGHUP", 1, create=True))
            stack.enter_context(patch.object(service.signal, "signal"))
            stack.enter_context(patch.object(service.tempfile, "TemporaryDirectory",
                                             return_value=contextlib.nullcontext(tmp)))
            release = stack.enter_context(patch.object(api, "tracked_release"))
            with self.assertRaisesRegex(RuntimeError, "ABI mismatch"):
                service.run(api, False)
            release.assert_not_called()

    def test_menu_self_test_only_when_stock_ready(self):
        with tempfile.TemporaryDirectory() as tmp, contextlib.ExitStack() as stack:
            stack.enter_context(patch.object(sys, "argv", ["camera", "diagnose"]))
            stack.enter_context(patch.object(api.time, "sleep"))
            stack.enter_context(patch.multiple(api.p, check_model=Mock(), identify=lambda: 2,
                                 stock=lambda: (Path("12"), Path("15")),
                                 uvc_counts=Mock(side_effect=[(0,0), (15,0)]*3)))
            stack.enter_context(patch.multiple(api, PENDING=Path(tmp)/"pending", guard=Mock(),
                                check_listeners=Mock(), rtc_processes=lambda: {15: 45}))
            check = stack.enter_context(patch.object(service, "diagnose_adapter"))
            api.PENDING.touch()
            api.main()
            check.assert_not_called()
            api.PENDING.unlink()
            api.main()
            check.assert_called_once()
            check.side_effect = RuntimeError("exit 112")
            with self.assertRaisesRegex(RuntimeError, "Leave pacing off"):
                api.main()

    def test_bundle_contains_verified_abi(self):
        with zipfile.ZipFile(io.BytesIO(manager.bundle())) as z:
            self.assertEqual(z.read("capture.so"), service.adapter())
            self.assertEqual(z.read("capture.so")[:5], b"\x7fELF\x01")
            self.assertIn("service.py", z.namelist())

    def test_startup_and_recovery_failures_remain_separate(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(service, "FAILURE", Path(tmp)/"error"):
            original = RuntimeError("no request")
            service.log_failure(original, "adapter startup")
            service.log_failure(original, "stock recovery")
            service.log_failure(RuntimeError("duplicate"), "stock recovery")
            with contextlib.redirect_stdout(io.StringIO()) as report:
                manager.show_errors()
            self.assertEqual(report.getvalue().count("no request"), 1)
            self.assertIn("stock recovery - RuntimeError: duplicate", report.getvalue())

    def test_boot_and_no_respawn(self):
        init = manager.SCRIPT.read_text(encoding="utf-8")
        self.assertIn("START=99", init)
        self.assertNotIn("procd_set_param respawn", init)


class RecoveryTests(unittest.TestCase):
    def test_diagnostics_report_save_wait_only_for_current_worker(self):
        cmd = ["/usr/bin/python3", "-B", manager.TARGET.as_posix(), "run", "boot"]
        instance = dict(command=cmd, running=True, pid=455)
        with tempfile.TemporaryDirectory() as tmp, \
             patch.multiple(service, health=lambda: None, SAVE_WAIT=Path(tmp)/"wait"), \
             patch.multiple(manager, service_instance=lambda: instance, enabled=lambda: True,
                            state=lambda _: "Starting or recovery pending", show_errors=Mock(),
                            probe=Mock()):
            for owner in ("455", "454"):
                service.SAVE_WAIT.write_text(owner)
                with contextlib.redirect_stdout(io.StringIO()) as output:
                    manager.diagnostics()
                self.assertEqual("Waiting for Klipper restart" in output.getvalue(), owner == "455")
                manager.probe.assert_not_called()

    def test_procd_absent_foreign_and_owned(self):
        with patch.object(manager, "owns_init", return_value=True), \
                patch.object(manager.subprocess, "check_output", return_value=b"{}") as query, \
                patch.object(manager.subprocess, "run") as run, \
                patch.object(service, "health", return_value=None):
            manager.control("stop")
            run.assert_not_called()
            query.return_value = b'{"k2-chamber-pacing":{"instances":{"other":{}}}}'
            with self.assertRaisesRegex(RuntimeError, "Unrecognized"):
                manager.control("stop")
            run.assert_not_called()
            query.return_value = (b'{"k2-chamber-pacing":{"instances":{"chamber":{"command":'
                                  b'["/usr/bin/python3","-B","/mnt/UDISK/bin/k2-chamber-pacing.pyz","run"]}}}}')
            manager.control("stop")
            run.assert_called_once()
            query.return_value = json.dumps({manager.INIT.name: {
                "instances": {"chamber": {"command": manager.BOOT_COMMAND}}}}).encode()
            manager.control("stop")
            self.assertEqual(run.call_count, 2)

    def test_boot_phase_uses_live_process_after_exec(self):
        instance = dict(command=manager.BOOT_COMMAND, pid=455)
        with patch.object(Path, "read_bytes", return_value=b"\0".join(
                os.fsencode(arg) for arg in manager.BOOT_COMMAND)) as cmdline:
            self.assertTrue(manager.waiting_for_storage(instance))
            cmdline.return_value = b"/usr/bin/python3\0-B\0"
            self.assertFalse(manager.waiting_for_storage(instance))
            cmdline.side_effect = FileNotFoundError()
            self.assertFalse(manager.waiting_for_storage(instance))

    def test_menu_distinguishes_stopped_and_starting_boot_instances(self):
        cmd = ["/usr/bin/python3", "-B", manager.TARGET.as_posix(), "run", "boot"]
        for running, expected in [(False, "stopped (boot) exit code 2"),
                                  (True, "running (boot) PID 455")]:
            instance = dict(command=cmd, running=running, pid=455, exit_code=2)
            with self.subTest(running=running), contextlib.ExitStack() as stack:
                out = stack.enter_context(contextlib.redirect_stdout(io.StringIO()))
                probe = Mock(return_value=0)
                stack.enter_context(patch.multiple(manager, enabled=lambda: True,
                                    state=lambda _: "Enabled, pacing inactive",
                                    probe=probe, show_errors=Mock()))
                stack.enter_context(patch.object(service, "health", return_value=None))
                stack.enter_context(patch.object(manager.subprocess, "check_output",
                                    return_value=json.dumps({manager.INIT.name: {
                                        "instances": {"chamber": instance}}}).encode()))
                manager.diagnostics()
                self.assertIn(expected, out.getvalue())
                if running:
                    probe.assert_not_called()
                    self.assertNotIn("Choose 1", out.getvalue())
                else:
                    probe.assert_called_once_with("diagnose")

    def test_stock_verification_requires_stable_listener_and_frames(self):
        with patch.object(api, "unique_stock"), patch.object(api, "check_listeners"), \
                patch.object(api.time, "sleep"), patch.object(api.p, "identify", return_value=2), \
                patch.object(api.p, "uvc_counts") as frames, patch.object(api, "rtc_processes") as rtc:
            rtc.return_value = {873: 882045}
            frames.side_effect = [(1, 0), (31, 0)]
            api.verify_stock()
            for before, after, count in [({}, {}, 31), ({1:1}, {1:2}, 31), ({1:1}, {1:1}, 1)]:
                frames.side_effect = [(1, 0), (count, 0)]
                rtc.side_effect = [before, after]
                with self.assertRaises(RuntimeError):
                    api.verify_stock()

    def test_rebind_timing_and_pid_identity(self):
        managed = Path("/proc/802"), Path("/proc/873")
        tasks = {856: 882014, 873: 882045}
        starts = {802: 881941, **tasks}
        def stat(path):
            return "0 (name) S 1 " + "0 "*17 + str(starts[int(path.parent.name)])
        with patch.object(Path, "read_text", stat), \
                patch.object(Path, "read_bytes", return_value=b"/usr/bin/webrtc_local\0"), \
                patch.object(os, "sysconf", create=True, return_value=100):
            self.assertEqual(api.late_duplicate(tasks, managed, 8817.1), {856: 882014})
            for when in [8750, 8820]:
                with self.assertRaises(RuntimeError):
                    api.late_duplicate(tasks, managed, when)
            for unexpected in [{**tasks, 901: 882090}, {873: 882045}, {**tasks, 856: 882015}]:
                with self.assertRaises(RuntimeError):
                    api.late_duplicate(unexpected, managed, 8817.1)
            # Another launcher can win the race even before cam_app starts.
            starts[856] = 881815
            earlier = {**tasks, 856: starts[856]}
            self.assertEqual(api.late_duplicate(earlier, managed, 8818, True), {856: 881815})
            for beginning, rebind in [(8818.15, 8819), (8818.2, 8819), (8800, 8819),
                                      (8818, 8818.1), (8818, 8819.45)]:
                with self.subTest(beginning=beginning, rebind=rebind), self.assertRaises(RuntimeError):
                    api.late_duplicate(earlier, managed, rebind, handoff_started=beginning)
            with self.assertRaisesRegex(RuntimeError, "prior empty check no"):
                api.late_duplicate(earlier, managed, 8818)
            for start in [881000, 882045, 882050]:
                starts[856] = start
                with self.assertRaises(RuntimeError):
                    api.late_duplicate({**tasks, 856: start}, managed, 8817.1)
                with self.assertRaises(RuntimeError):
                    api.late_duplicate({**tasks, 856: start}, managed, 8817.1, True)

    def test_failed_process_scan_cannot_establish_empty_snapshot(self):
        with tempfile.TemporaryDirectory() as tmp, contextlib.ExitStack() as stack:
            receipt = Path(tmp)/"pending"
            reconcile = Mock(side_effect=RuntimeError("unverified listeners"))
            stack.enter_context(patch.multiple(api, PENDING=receipt, boot_time=lambda: 8818,
                                protected_release=lambda device: contextlib.nullcontext([device]),
                                rtc_processes=Mock(side_effect=OSError("scan failed")),
                                reconcile=reconcile))
            stack.enter_context(patch.object(api.p, "CONTROL", Path(tmp)))
            with contextlib.redirect_stderr(io.StringIO()), self.assertRaisesRegex(
                    RuntimeError, "unverified listeners"):
                with api.tracked_release(2):
                    pass
            reconcile.assert_called_once_with({}, None, empty_snapshot=False, pacing_listener=None,
                                              handoff_started=None)
            self.assertEqual(receipt.read_text(), "2")

    def test_v1_and_new_recovery_records_require_verified_single_listener(self):
        with tempfile.TemporaryDirectory() as tmp, contextlib.ExitStack() as stack:
            receipt = Path(tmp)/"pending"
            reconcile = Mock()
            verify = Mock()
            stack.enter_context(patch.multiple(api, guard=Mock(), boot_time=lambda: 8820,
                                rtc_processes=lambda: {856: 882014, 873: 882045},
                                PENDING=receipt, reconcile=reconcile, verify_stock=verify))
            stack.enter_context(patch.multiple(api.p, check_model=Mock(), identify=lambda: 2, restore=Mock()))
            stack.enter_context(patch.object(sys, "argv", ["camera", "restore"]))
            for data in ['2', '{"device":2,"rebind":8818.0}']:
                receipt.write_text(data)
                verify.side_effect = RuntimeError("still duplicated")
                with self.assertRaisesRegex(RuntimeError, "still duplicated"):
                    api.main()
                self.assertTrue(receipt.exists())
                self.assertEqual(reconcile.call_args.args[0], {})
                self.assertEqual(reconcile.call_args.kwargs["empty_snapshot"], data != "2")
                self.assertAlmostEqual(reconcile.call_args.args[1], 8820 if data=="2" else 8818, delta=1)
                verify.side_effect = None
                api.main()
                self.assertFalse(receipt.exists())


class StockRepairTests(unittest.TestCase):
    """Reproduce RC2 with a dead camera PID and two distinct WebRTC listeners."""

    def setUp(self):
        stack = contextlib.ExitStack()
        self.addCleanup(stack.close)
        use = stack.enter_context
        self.root = root = Path(use(tempfile.TemporaryDirectory()))
        (root/"proc"/"net").mkdir(parents=True)
        (root/"proc"/"net"/"tcp").write_text("header\n")
        (root/"driver").touch()
        (root/"tmp").mkdir()
        (root/"tmp"/".video_3-1:1.0").write_text(str(api.p.LINK))
        pending = root/"pending"
        pending.write_text("[2,10254,470000]")
        use(patch.multiple(api.p, CONTROL=root, CAM_PID=root/"cam.pid", RTC_PID=root/"rtc.pid",
                           check_model=Mock(), identify=Mock(return_value=2),
                           camera_compatibility=Mock(), stock_hardware=Mock(),
                           uvc_counts=Mock(side_effect=[(2,0), (14,0), (15,0), (45,0)])))
        api.p.CAM_PID.write_text("10371")
        api.p.RTC_PID.write_text("10378")
        use(patch.multiple(service, firmware=Mock(), health=Mock(return_value=None), adapter=Mock()))

        def path(name):
            # Only redirect printer paths. NamedTemporaryFile already creates
            # the replacement PID file inside the test directory.
            if name in ("/proc", "/proc/net", "/tmp/.video_3-1:1.0"):
                return root / name.lstrip("/")
            self.assertTrue(Path(name).is_relative_to(root))
            return Path(name)

        use(patch.multiple(api, PENDING=pending, Path=path, guard=Mock(),
                           check_listeners=Mock(wraps=api.check_listeners)))
        use(patch.object(api.p, "Path", path))
        use(patch.object(api.time, "sleep"))
        use(patch.object(api.os, "readlink", lambda file: file.read_text()))
        use(patch.object(api.os, "pidfd_open", lambda pid: pid, create=True))
        use(patch.object(api.os, "close"))
        use(patch.object(api.select, "select", return_value=([10254], [], [])))
        self.signal = use(patch.object(api.signal, "pidfd_send_signal", create=True,
                                      side_effect=self.retire))
        self.launch = use(patch.object(api.subprocess, "run", side_effect=self.launch_camera))
        use(patch.object(sys, "argv", ["camera", "resume"]))
        self.process(10254, api.p.RTC, 470000)
        self.process(10378, api.p.RTC, 477430)

    def process(self, pid, exe, start):
        task = self.root/"proc"/str(pid)
        task.mkdir()
        (task/"exe").write_text(exe)
        (task/"stat").write_text("%d (proc) S 1 " % pid + "0 "*17 + str(start))
        args = api.p.CAM_ARGS if exe == api.p.CAM else ()
        (task/"cmdline").write_bytes(b"\0".join(map(os.fsencode, (exe, *args))) + b"\0")
        (task/"fd").mkdir()
        if exe == api.p.RTC:
            # Each listener also has a connected viewer on its own socket.
            with (self.root/"proc"/"net"/"tcp").open("a") as tcp:
                for fd, state in ((4, "0A"), (5, "01")):
                    inode = pid * 10 + fd
                    (task/"fd"/str(fd)).write_text("socket:[%d]" % inode)
                    tcp.write("0: 00000000:1F40 peer %s q t r u m %d\n" % (state, inode))
        else:
            (task/"fd"/"4").write_text("/dev/video0")
        return task

    def retire(self, pid, sig):
        self.assertEqual((pid, sig), (10254, api.signal.SIGTERM))
        (self.root/"proc"/str(pid)/"exe").unlink()

    def launch_camera(self, command, **kwargs):
        self.assertEqual(command, ["start-stop-daemon", "-S", "-b", "-m", "-p",
                                   str(api.p.CAM_PID), "--exec", api.p.CAM, "--", *api.p.CAM_ARGS])
        self.process(10800, api.p.CAM, 490000)
        api.p.CAM_PID.write_text("10800")

    def test_pending_upgrade_can_repair_without_a_working_camera(self):
        service.action("eligible", api)
        self.launch.assert_not_called()
        self.signal.assert_not_called()
        api.main()
        self.launch.assert_called_once()
        self.signal.assert_called_once()
        self.assertEqual(api.rtc_processes(), {10378: 477430})
        self.assertTrue(all(c.kwargs["allow_viewers"] for c in api.check_listeners.call_args_list))
        self.assertFalse(api.PENDING.exists())
        self.assertEqual(api.p.uvc_counts.call_count, 4)

    def rc2_rebind(self, extra=21, managed=324):
        # The old worker saw no listeners before rebind. Both listeners
        # survived the loss of cam_app and a much later manual repair.
        api.PENDING.write_text('{"device":2,"rebind":4772.0}')
        for pid, delta in ((10254, extra), (10378, managed)):
            task = self.root/"proc"/str(pid)
            (task/"stat").write_text("%d (proc) S 1 " % pid + "0 "*17 + str(477200 + delta))

    def test_rc2_empty_snapshot_after_cam_app_restarted_on_previous_update(self):
        self.rc2_rebind()
        self.process(10800, api.p.CAM, 477200 + 522127)
        api.p.CAM_PID.write_text("10800")
        with patch.object(os, "sysconf", create=True, return_value=100):
            service.action("eligible", api)
            api.main()
        self.launch.assert_not_called()
        self.signal.assert_called_once_with(10254, api.signal.SIGTERM)
        self.assertEqual(api.rtc_processes(), {10378: 477524})
        self.assertFalse(api.PENDING.exists())
        self.assertEqual(api.p.uvc_counts.call_count, 4)

    def test_rc2_empty_snapshot_relaunch_and_cleanup_in_one_update(self):
        self.rc2_rebind()
        with patch.object(os, "sysconf", create=True, return_value=100):
            api.main()
        self.launch.assert_called_once()
        self.signal.assert_called_once_with(10254, api.signal.SIGTERM)
        self.assertEqual(api.rtc_processes(), {10378: 477524})
        self.assertFalse(api.PENDING.exists())

    def test_rc2_viewer_alone_cannot_prove_listener_ownership(self):
        self.rc2_rebind()
        self.process(10371, api.p.CAM, 477200 + 522127)
        (self.root/"proc"/"10254"/"fd"/"4").unlink()
        with patch.object(os, "sysconf", create=True, return_value=100):
            with self.assertRaisesRegex(RuntimeError, "Unexpected WebRTC listener"):
                api.main()
        self.assert_unmodified()

    def test_rc2_multiple_camera_processes_keep_recovery_pending(self):
        self.rc2_rebind()
        self.process(10371, api.p.CAM, 477200 + 522127)
        self.process(10800, api.p.CAM, 477200 + 522130)
        with patch.object(os, "sysconf", create=True, return_value=100):
            with self.assertRaisesRegex(RuntimeError, "Cannot verify replacement"):
                api.main()
        self.assert_unmodified()

    def test_later_camera_does_not_authorize_unrelated_listeners(self):
        self.process(10800, api.p.CAM, 477200 + 522127)
        api.p.CAM_PID.write_text("10800")
        with patch.object(os, "sysconf", create=True, return_value=100):
            for extra, managed in [(-1, 324), (0, 324), (324, 324), (325, 324), (21, 1900)]:
                with self.subTest(extra=extra, managed=managed):
                    self.rc2_rebind(extra, managed)
                    with self.assertRaisesRegex(RuntimeError, "listener timing"):
                        api.reconcile({}, 4772.0, empty_snapshot=True, resume=True)
            self.rc2_rebind()
            with self.assertRaisesRegex(RuntimeError, "listener timing"):
                api.reconcile({}, 4772.0, empty_snapshot=False, resume=True)
        self.launch.assert_not_called()
        self.signal.assert_not_called()
        self.assertTrue(api.PENDING.exists())

    def test_removal_adopts_only_the_verified_replacement_without_relaunch(self):
        sys.argv[1] = "restore"
        self.process(10601, api.p.CAM, 480000)
        api.main()
        self.launch.assert_not_called()
        self.assertEqual(api.p.CAM_PID.read_text().strip(), "10601")
        self.assertFalse(api.PENDING.exists())

    def test_missing_listener_restarts_without_relaunching_camera(self):
        self.process(10371, api.p.CAM, 477330)
        for pid in (10254, 10378):
            shutil.rmtree(self.root/"proc"/str(pid))

        def launch_listener(command, **kwargs):
            self.assertEqual(command, ["start-stop-daemon", "-S", "-b", "-m", "-p",
                                       str(api.p.RTC_PID), "--exec", api.p.RTC])
            self.process(10900, api.p.RTC, 490100)
            api.p.RTC_PID.write_text("10900")

        self.launch.side_effect = launch_listener
        api.main()
        self.launch.assert_called_once()
        self.signal.assert_not_called()
        self.assertFalse(api.PENDING.exists())

    def test_automatic_handoff_keeps_receipt_if_last_socket_is_not_listening(self):
        self.process(10371, api.p.CAM, 477330)
        self.retire(10254, api.signal.SIGTERM)
        api.PENDING.unlink()
        api.check_listeners.side_effect = RuntimeError("missing listener")
        with patch.object(api, "protected_release", return_value=contextlib.nullcontext([2])), \
                self.assertRaisesRegex(RuntimeError, "missing listener"):
            with api.tracked_release(2):
                pass
        self.assertTrue(api.PENDING.exists())
        self.signal.assert_not_called()

    def test_stalled_video_keeps_repair_pending(self):
        api.p.uvc_counts.side_effect = None
        api.p.uvc_counts.return_value = (4, 0)
        with self.assertRaises(api.p.StockUnavailable):
            api.main()
        self.launch.assert_called_once()
        self.signal.assert_not_called()
        self.assertTrue(api.PENDING.exists())

    def test_reused_pid_is_never_replaced_or_signalled(self):
        self.process(10371, "/bin/other", 480000)
        with self.assertRaisesRegex(RuntimeError, "Check stock PID"):
            api.main()
        self.assert_unmodified()

    def test_wrong_arguments_and_multiple_candidates_are_rejected(self):
        task = self.process(10601, api.p.CAM, 480000)
        (task/"cmdline").write_bytes(b"other\0")
        with self.assertRaisesRegex(RuntimeError, "1080p15"):
            api.main()
        self.process(10700, api.p.CAM, 480100)
        with self.assertRaisesRegex(RuntimeError, "Ambiguous"):
            api.main()
        self.assert_unmodified()

    def test_incompatible_hardware_and_changed_device_are_rejected(self):
        api.p.stock_hardware.side_effect = RuntimeError("wrong firmware")
        with self.assertRaisesRegex(RuntimeError, "wrong firmware"):
            service.action("eligible", api)
        with self.assertRaisesRegex(RuntimeError, "wrong firmware"):
            api.main()
        api.p.identify.return_value = 3
        with self.assertRaisesRegex(RuntimeError, "Camera changed"):
            api.main()
        self.assert_unmodified()

    def assert_unmodified(self):
        self.launch.assert_not_called()
        self.signal.assert_not_called()
        self.assertTrue(api.PENDING.exists())
        self.assertEqual(api.p.CAM_PID.read_text(), "10371")


class InstallationTests(unittest.TestCase):
    stop_and_verify = staticmethod(manager.stopped)

    def setUp(self):
        stack = contextlib.ExitStack()
        self.addCleanup(stack.close)
        self.root = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        self.target = self.root/"test.pyz"
        self.init = self.root/"init"
        self.boot = self.root/"boot"
        self.health = Mock(return_value=None)
        self.probe = Mock(return_value=0)
        self.control = Mock()
        self.stopped = Mock()
        stack.enter_context(patch.multiple(manager, TARGET=self.target, INIT=self.init, BOOT=self.boot,
                            PENDING=self.root/"pending", probe=self.probe, control=self.control,
                            stopped=self.stopped))
        stack.enter_context(patch.object(service, "health", self.health))
        stack.enter_context(patch.object(os, "fchmod", create=True))
        self.links = {}
        real_symlink = Path.is_symlink
        real_exists = os.path.lexists
        real_unlink = Path.unlink

        def unlink(path):
            if path in self.links:
                del self.links[path]
            else:
                real_unlink(path)

        # Windows user accounts may not have permission to create symlinks.
        stack.enter_context(patch.object(Path, "symlink_to", lambda path, link: self.links.update({path:link})))
        stack.enter_context(patch.object(Path, "is_symlink", lambda path: path in self.links or real_symlink(path)))
        stack.enter_context(patch.object(os.path, "lexists", lambda path: path in self.links or real_exists(path)))
        stack.enter_context(patch.object(os, "readlink", lambda path: self.links[path]))
        stack.enter_context(patch.object(Path, "unlink", unlink))

    def legacy_install(self, enabled=True):
        manager.install(self.target, manager.bundle())
        self.init.write_bytes(LEGACY_LAUNCHER)
        if enabled:
            self.boot.symlink_to(manager.LINK)
        self.assertEqual(manager.enabled(), enabled)
        self.assertFalse(manager.current())

    def test_upgrade_launcher_with_unchanged_package(self):
        self.legacy_install()
        self.assertEqual(manager.main("eligible"), 0)
        self.health.return_value = {"frames": 75}
        self.assertFalse(manager.current())
        self.assertEqual(manager.state(self.target), "Update available")
        self.health.return_value = None

        def control(action):
            self.health.return_value = {"frames": 75} if action == "start" else None
        self.control.side_effect = control
        manager.change("update")
        self.assertEqual(self.init.read_bytes(), manager.launcher())
        self.assertTrue(manager.enabled() and manager.current())
        manager.change("update")
        self.assertEqual([c.args[0] for c in self.control.call_args_list], ["stop", "start"])

    def test_failed_launcher_upgrade_preserves_prior_service_for_retry(self):
        self.legacy_install()
        with patch.object(manager, "start", side_effect=RuntimeError("failed")), \
                self.assertRaisesRegex(RuntimeError, "failed"):
            manager.change("update")
        self.assertEqual(self.init.read_bytes(), LEGACY_LAUNCHER)
        self.assertTrue(manager.enabled())
        self.assertFalse(manager.current())
        self.assertEqual(manager.main("eligible"), 0)

    def test_disabled_launcher_stays_disabled(self):
        self.legacy_install(enabled=False)
        manager.change("update")
        self.assertEqual(self.init.read_bytes(), manager.launcher())
        self.assertTrue(manager.current())
        self.assertFalse(manager.enabled())
        self.control.assert_not_called()

    def test_preserve_customized_launcher(self):
        self.legacy_install()
        custom = LEGACY_LAUNCHER + b"# customized\n"
        self.init.write_bytes(custom)
        with self.assertRaisesRegex(RuntimeError, "modified camera service"):
            manager.change("update")
        self.assertEqual(self.init.read_bytes(), custom)
        self.control.assert_not_called()

    def test_camera_reader_and_save_recovery_packaged_for_fresh_and_existing_installs(self):
        def control(action):
            self.health.return_value = {"frames": 75} if action == "start" else None
        self.control.side_effect = control
        for action in ("install", "update"):
            if action == "update":
                manager.install(self.target, self.alternate())
                self.assertFalse(manager.current())
            manager.change(action)
            self.assertTrue(manager.current() and manager.enabled())
            with zipfile.ZipFile(self.target) as package:
                self.assertIn(b"def mapped_reader(", package.read("chamber_usb.py"))
                self.assertIn(b"with p.mapped_reader(", package.read("__main__.py"))
                self.assertIn(b"def probe_queue(", package.read("__main__.py"))
                self.assertIn(b"single or full_start", package.read("__main__.py"))
                self.assertIn(b"class FrameTimeout(", package.read("__main__.py"))
                self.assertIn(b"def repair_process(", package.read("__main__.py"))
                self.assertIn(b"original_camera or replaced_camera", package.read("__main__.py"))
                self.assertNotIn(b"heater_bed=target", package.read("chamber_usb.py"))
                self.assertIn(b"timeout_retry_used", package.read("service.py"))
                self.assertIn(b"confirmed_triples=stream.confirmed_triples", package.read("service.py"))
                self.assertIn(b"raw_frames=True", package.read("service.py"))
                self.assertIn(b"def wait_for_restart(", package.read("service.py"))
                self.assertIn(b"k2-klippy-code-restart-required", package.read("service.py"))
                self.assertIn(b"service.wait_for_restart()", package.read("__main__.py"))
                self.assertIn(b"exc.handoff_started = api.boot_time()", package.read("service.py"))
            self.control.reset_mock()
            manager.change("update")
            self.control.assert_not_called()

    def test_fresh_install_active_upgrade_and_restore(self):
        def control(action):
            self.health.return_value = {"frames": 75} if action == "start" else None
        self.control.side_effect = control
        manager.change("install")
        self.assertTrue(manager.current())
        self.assertTrue(manager.enabled())
        manager.change("update")
        self.control.assert_called_once_with("start")
        old = manager.bundle()
        with patch.object(manager, "bundle", return_value=self.alternate()):
            manager.change("update")
            self.assertTrue(manager.current())
            self.assertNotEqual(self.target.read_bytes(), old)
        manager.change("remove")
        self.assertFalse(self.links or self.init.exists() or self.target.exists())

    def alternate(self):
        with patch.object(manager, "FILES", ("__main__.py",)):
            return manager.bundle()

    def test_absent_service_skips_stop_but_keeps_recovery_and_cleanup(self):
        manager.install(self.target, self.alternate())
        manager.create_init()
        manager.PENDING.write_text("2")
        self.assertEqual(manager.main("eligible"), 1)
        with self.assertRaisesRegex(RuntimeError, "Recovery pending"):
            manager.change("install")
        self.stopped.side_effect = RuntimeError("retry")
        with self.assertRaisesRegex(RuntimeError, "retry"):
            manager.change("remove")
        self.assertTrue(manager.PENDING.exists() and self.init.exists() and self.target.exists())
        self.stopped.side_effect = manager.PENDING.unlink
        manager.change("remove")
        self.assertFalse(self.init.exists() or self.target.exists() or manager.PENDING.exists())
        manager.change("remove")
        self.assertEqual(self.stopped.call_count, 2)

    def test_pending_recovery_offers_update_only_for_enabled_older_package(self):
        manager.install(self.target, self.alternate())
        manager.create_init()
        manager.PENDING.write_text("[2, 30, 55]")
        with patch.object(manager, "service_instance", return_value=None):
            for state in ("disabled", "older", "current"):
                if state == "older":
                    self.boot.symlink_to(manager.LINK)
                if state == "current":
                    manager.install(self.target, manager.bundle())
                with self.subTest(state=state), contextlib.redirect_stdout(io.StringIO()) as out:
                    manager.diagnostics()
                    self.assertEqual("Update installer / apply updates" in out.getvalue(), state == "older")
                    self.assertIn("remove pacing", out.getvalue())
                    self.assertTrue(manager.PENDING.exists())
                    self.control.assert_not_called()

    def test_update_can_finish_pending_recovery_without_uninstalling(self):
        self.legacy_install()
        manager.PENDING.write_text("2")
        with patch.object(manager, "service_instance") as instance:
            instance.return_value = {"running": True}
            self.assertEqual(manager.main("eligible"), 1)
            with self.assertRaisesRegex(RuntimeError, "Recovery pending"):
                manager.change("update")
            instance.return_value = {"running": False}
            self.assertEqual(manager.main("eligible"), 0)
            self.stopped.assert_not_called()
            self.probe.side_effect = lambda action: int(action == "eligible")
            with self.assertRaisesRegex(RuntimeError, "Cannot finish"):
                manager.change("update")
            self.stopped.assert_not_called()
            self.probe.side_effect = None
            with self.assertRaisesRegex(RuntimeError, "still pending"):
                manager.change("update")
            self.control.assert_not_called()
            self.assertTrue(manager.PENDING.exists() and manager.enabled())
            self.assertEqual(self.init.read_bytes(), LEGACY_LAUNCHER)
            def resume(*, resume):
                self.assertTrue(resume)
                if manager.PENDING.exists():
                    manager.PENDING.unlink()
            self.stopped.side_effect = resume
            def control(action):
                self.health.return_value = {"frames": 75} if action == "start" else None
            self.control.side_effect = control
            manager.change("update")
            self.assertTrue(manager.enabled() and manager.current())
            self.assertFalse(manager.PENDING.exists())

    def test_option_one_resumes_an_enabled_stopped_worker_with_viewers(self):
        self.legacy_install()
        manager.PENDING.write_text("[2, 20826, 127073]")
        def probe(action):
            if action == "resume" and manager.PENDING.exists():
                manager.PENDING.unlink()
            return 0
        def control(action):
            self.health.return_value = {"frames": 75} if action == "start" else None
        self.control.side_effect = control
        self.stopped.side_effect = self.stop_and_verify
        with patch.object(manager, "service_instance", return_value={"running": False}), \
                patch.dict(sys.modules, {"fcntl": Mock(LOCK_EX=2, LOCK_NB=4)}), \
                patch.multiple(service, LOCK=self.root/"lock", HEALTH=Mock()):
            self.probe.side_effect = lambda action: int(action == "resume")
            with self.assertRaisesRegex(RuntimeError, "Cannot verify chamber video"):
                manager.change("install")
            self.control.assert_not_called()
            self.assertTrue(manager.PENDING.exists())
            self.probe.side_effect = probe
            manager.change("install")
        self.assertTrue(manager.enabled() and manager.current())
        self.assertFalse(manager.PENDING.exists())
        self.assertNotIn("safe-stop", [call.args[0] for call in self.probe.call_args_list])

    def test_no_auto_enrollment_or_diagnostic_activation(self):
        with self.assertRaises(RuntimeError):
            manager.change("update")
        manager.install(self.target, self.alternate())
        manager.change("update")
        self.assertTrue(manager.current())
        self.assertFalse(self.links or self.init.exists())
        self.control.assert_not_called()

    def test_install_fails_before_boot_and_restores_previous_package(self):
        for prior in (False, True):
            if prior:
                manager.install(self.target, self.alternate())
            with patch.object(manager.time, "monotonic", side_effect=[0, 40]), \
                    self.assertRaisesRegex(RuntimeError, "frame delivery"):
                manager.change("install")
            self.assertFalse(self.links or self.init.exists())
            self.assertEqual(self.target.exists(), prior)
            if prior:
                self.assertEqual(self.target.read_bytes(), self.alternate())
            self.control.assert_called_with("stop")
            self.stopped.assert_called()

    def test_incompatible_hardware_and_foreign_service_preserved(self):
        self.probe.return_value = 1
        with self.assertRaisesRegex(RuntimeError, "checks failed"):
            manager.change("install")
        self.assertFalse(self.init.exists() or self.target.exists())
        self.init.write_bytes(b"user script")
        for action in ("remove", "install", "update"):
            with self.assertRaises(RuntimeError):
                manager.change(action)
        self.assertEqual(self.init.read_bytes(), b"user script")
        self.control.assert_not_called()
