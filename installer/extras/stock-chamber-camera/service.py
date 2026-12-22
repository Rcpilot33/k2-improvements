"""Continuous capture for the verified F008 firmware. No printer commands."""
import contextlib
import hashlib
import json
import os
from pathlib import Path
import queue
import signal
import threading
import socket
import struct
import subprocess
import sys
import tempfile
import time
import zipfile

import chamber_usb as p

require = p.require
TARGET = Path("/mnt/UDISK/bin/k2-chamber-pacing.pyz")
HEALTH = Path("/var/run/k2-chamber-pacing.json")
LOCK = Path("/var/run/k2-chamber-pacing.lock")
SAVE_LOCK = Path("/tmp/k2-save-config-restart.lock")
SAVE_ARMED = Path("/tmp/k2-save-config-restart.armed")
CODE_RESTART = Path("/tmp/k2-klippy-code-restart-required")
SAVE_WAIT = Path("/var/run/k2-chamber-pacing.wait")
SAVE_TIMEOUT = 300
CAM_HASH = "28273d14f09014116165984392123920703ebe42bfd9caaa44918c8be7b7203d"
RTC_HASH = "1d0f55f03e8ef8ce1ba868a0a700a07dc195a2b5b473480cb53e3938c82de8b3"
ADAPTER_HASH = "d28f1739c65b6c2fc1f49ff49d15e70ebe59c64580b888367ce24ba2e4cffea8"
SLOT = 1024 * 1024
WORD = struct.Struct("<I")


FAILURE = Path("/var/run/k2-chamber-pacing.error")
stage = "service startup"


def log_failure(exc, phase=None):
    """Keep the first failure and any later recovery error for this boot."""
    if getattr(exc, "_camera_reported", False):
        return
    exc._camera_reported = True
    message = "%s - %s: %s" % (phase or stage, type(exc).__name__, exc)
    line = ascii(" ".join(message.split()))[1:-1][:650]
    print(line, file=sys.stderr, flush=True)
    try:
        with FAILURE.open("a", encoding="ascii") as out:
            if out.tell() < 2048:
                print(line, file=out)
    except OSError:
        pass


def firmware():
    p.check_model()
    for name, digest in ((p.CAM, CAM_HASH), (p.RTC, RTC_HASH)):
        require(hashlib.sha256(Path(name).read_bytes()).hexdigest() == digest,
                "Unverified stock camera application " + name)
    require(os.uname().machine in ("armv7l", "armv8l") and
            Path("/lib/ld-linux-armhf.so.3").exists(), "Requires ARM hard-float firmware")
    require(any(line.split()[1:3] == ["/tmp", "tmpfs"] for line in
                Path("/proc/mounts").read_text().splitlines()), "Require RAM-backed /tmp")


def adapter():
    if Path(__file__).is_file():
        binary = Path(__file__).with_name("capture.so").read_bytes()
    else:
        with zipfile.ZipFile(sys.argv[0]) as archive:
            binary = archive.read("capture.so")
    require(hashlib.sha256(binary).hexdigest() == ADAPTER_HASH, "Adapter checksum mismatch")
    return binary


# Load the actual adapter in a separate process. Its constructor can call
# _exit, so never load it in the installer or camera recovery process.
# Only a private RAM file and socket are used. No USB or video device opens.
PROBE = """
import ctypes, struct, sys
lib = ctypes.CDLL(sys.argv[1], use_errno=True)
def control(code, *words):
    data = ctypes.create_string_buffer(struct.pack('<%dI' % len(words), *words), 204)
    if lib.ioctl(f.fileno(), ctypes.c_ulong(code), data) != 0:
        raise OSError(ctypes.get_errno(), 'adapter request 0x%x' % code)
    return struct.unpack_from('<17I', data)
with open(sys.argv[2], 'r+b', buffering=0) as f:
    control(0xc0cc5605, 1, 1920, 1080, 0x34363248)
    control(0xc0145608, 3, 1, 1)
    for slot in range(3):
        buf = [slot, 1] + [0]*10 + [1]
        control(0xc0445609, *buf)
        control(0xc044560f, *buf)
    control(0x40045612, 1)
    frame = control(0xc0445611, 1)
    control(0x40045613, 1)
    if frame[0] != 0 or frame[2] != 1:
        raise RuntimeError('Invalid test buffer')
"""


def adapter_check(directory, library):
    with open(directory / "probe", "x+b", buffering=0) as frames:
        frames.truncate(3*SLOT)
        parent, peer = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
        with parent, peer:
            parent.settimeout(1)
            parent.sendall(WORD.pack(1))
            env = dict(os.environ, K2_FRAME_FD=str(frames.fileno()), K2_REQUEST_FD=str(peer.fileno()))
            try:
                result = subprocess.run(
                    [sys.executable, "-I", "-B", "-c", PROBE, str(library), frames.name],
                    env=env, pass_fds=(frames.fileno(), peer.fileno()), timeout=6,
                    stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
            except subprocess.TimeoutExpired:
                raise RuntimeError("Adapter probe timed out") from None
            if result.returncode == 112:
                raise RuntimeError("Adapter rejected the frame file or socket (exit 112)")
            if result.returncode:
                lines = result.stderr.decode(errors="replace").splitlines()
                detail = ascii(lines[-1][:180]) if lines else "no error text"
                raise RuntimeError("Adapter probe exited %d. %s" % (result.returncode, detail))
            peer.close()
            require(parent.recv(8) == WORD.pack(0), "Missing adapter test request")


def diagnose_adapter():
    firmware()
    with tempfile.TemporaryDirectory(prefix="k2-camera-check-", dir="/tmp") as tmp:
        directory = Path(tmp)
        library = directory / "capture.so"
        library.write_bytes(adapter())
        adapter_check(directory, library)
    print("Adapter self-test passed. Stock capture was left running.")


def health():
    try:
        record = json.loads(HEALTH.read_text())
        if (0 <= time.monotonic() - record["at"] < 4 and
                (Path("/proc") / str(record["owner"]) / "cmdline").read_bytes().split(b"\0")[2:4]
                == [bytes(TARGET), b"run"] and
                p.identify() == record["device"] and
                os.readlink("/proc/%d/exe" % record["camera"]) == p.CAM and
                os.readlink("/proc/%d/exe" % record["rtc"]) == p.RTC):
            return record
    except (ValueError, OSError, TypeError, KeyError):
        pass
    return None


def publish(record):
    with tempfile.NamedTemporaryFile(dir=HEALTH.parent, mode="w", delete=False) as f:
        json.dump(record, f)
    os.replace(f.name, HEALTH)


class Consumer:
    """Use demand from cam_app as the delivery acknowledgement. Never queue video."""
    def __init__(self, link, frames):
        self.link, self.frames = link, frames
        self.slot = None
        self.count = 0

    def request(self):
        data = self.link.recv(8)
        require(len(data) == WORD.size, "Camera adapter disconnected")
        self.slot, = WORD.unpack(data)
        require(self.slot < 3, "Invalid frame slot")

    def deliver(self, data):
        if self.slot is None:
            self.request()
        require(0 < len(data) <= SLOT, "Invalid frame length")
        require(os.pwrite(self.frames, data, self.slot*SLOT) == len(data), "Short frame write")
        self.link.sendall(WORD.pack(len(data)))
        self.slot = None
        self.count += 1


@contextlib.contextmanager
def child(argv, **options):
    with subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                          **options) as proc:
        try:
            yield proc
        finally:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=3)


@contextlib.contextmanager
def camera(directory, library):
    # The input must have a real path for cam_app's realpath and mmap calls.
    # Omit its -c lookup of the removed hotplug JSON. We verified the exact
    # firmware, not just the vendor support list, before releasing the device.
    with open(directory / "frames", "x+b", buffering=0) as frames:
        frames.truncate(3*SLOT)
        parent, peer = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
        with parent, peer:
            parent.settimeout(8)
            env = dict(os.environ, LD_PRELOAD=str(library), K2_FRAME_FD=str(frames.fileno()),
                       K2_REQUEST_FD=str(peer.fileno()))
            with child([p.CAM, "-i", frames.name, "-t", "0", "-w", "1920", "-h", "1080",
                        "-f", "15"], env=env, pass_fds=(frames.fileno(), peer.fileno())) as cam:
                peer.close()
                consumer = Consumer(parent, frames.fileno())
                try:
                    consumer.request()
                except (RuntimeError, OSError) as exc:
                    try:
                        status = cam.wait(timeout=.25)
                    except subprocess.TimeoutExpired:
                        raise RuntimeError("No initial frame request. %s" % exc) from exc
                    raise RuntimeError("cam_app exited %d before the first frame request. %s" %
                                       (status, exc)) from exc
                parent.settimeout(.4)
                yield cam, consumer


@contextlib.contextmanager
def viewer(api, *, retry=False):
    # Stock firmware can launch its own listener during the handoff. Reuse it.
    # Never take ownership of, or send a signal to, an unknown process here.
    with contextlib.ExitStack() as stack:
        fallback = None
        until = time.monotonic() + 5
        while not api.rtc_processes() and time.monotonic() < until:
            require(not p.STOP, "Cancelled")
            time.sleep(.2)
        require(not p.STOP, "Cancelled")
        if not api.rtc_processes():
            fallback = stack.enter_context(child([p.RTC]))
        until = time.monotonic() + 5
        survivor = previous = None
        while True:
            require(not p.STOP, "Cancelled")
            tasks = api.rtc_processes()
            require(survivor is None or tasks == survivor, "WebRTC changed after handoff")
            if len(tasks) > 1:
                require(len(tasks) == 2 and fallback is not None and
                        fallback.pid in tasks and fallback.poll() is None,
                        "Multiple WebRTC processes without a verified fallback: %s" % sorted(tasks))
            if tasks:
                try:
                    api.check_listeners(tasks, allow_viewers=True)
                except RuntimeError:
                    previous = None
                else:
                    if len(tasks) == 2:
                        # Firmware raced our launch. Recheck both listeners and
                        # start ticks before releasing only our own Popen child.
                        api.guard(require_idle=not retry)
                        require(api.rtc_processes() == tasks and fallback.poll() is None,
                                "WebRTC changed during startup handoff")
                        api.check_listeners(tasks, allow_viewers=True)
                        survivor = {pid: tick for pid, tick in tasks.items() if pid != fallback.pid}
                        stack.close()
                        fallback = previous = None
                    elif previous == tasks:
                        break
                    else:
                        previous = tasks
            else:
                previous = None
            require(time.monotonic() < until, "No stable WebRTC listener")
            time.sleep(.2)
        yield tasks


@contextlib.contextmanager
def health_worker(check):
    """Keep /proc scans and health-file writes out of the USB read loop."""
    updates = queue.Queue(maxsize=1)
    failed = []
    stop = threading.Event()

    def monitor():
        try:
            while not stop.is_set():
                event = updates.get()
                if event is None:
                    return
                check(event)
        except Exception as exc:
            failed.append(exc)

    def report(stream):
        if failed:
            raise failed[0]
        try:
            updates.put_nowait(dict(at=time.monotonic(), frames=stream.delivered,
                                    reader="hybrid", usb_buffer="mapped",
                                    extra_frames=stream.counts.extra_frames,
                                    peak_queue=stream.peak_queue,
                                    max_gap_ms=round(stream.counts.max_gap*1000, 1),
                                    confirmed_boundaries=stream.confirmed_boundaries,
                                    confirmed_pairs=stream.confirmed_pairs,
                                    late_idle_pairs=stream.late_idle_pairs,
                                    confirmed_triples=stream.confirmed_triples,
                                    resyncs=stream.resyncs,
                                    late=stream.late, max_delivery_ms=round(stream.max_sink_ms, 1)))
        except queue.Full:
            raise RuntimeError("Camera health check stalled") from None

    thread = threading.Thread(target=monitor, daemon=True)
    thread.start()
    try:
        yield report
    finally:
        stop.set()
        with contextlib.suppress(queue.Full):
            updates.put_nowait(None)
        thread.join(3)
        require(not thread.is_alive(), "Camera health worker did not stop")


def capture(api, device, size, choices, directory, library, *, retry=False):
    global stage
    stage = "cam_app adapter startup"
    with contextlib.ExitStack() as stack:
        cam, consumer = stack.enter_context(camera(directory, library))
        stage = "WebRTC startup"
        listeners = stack.enter_context(viewer(api, retry=retry))
        api.guard(require_idle=not retry)
        require(p.identify() == device, "Camera changed")
        with open("/dev/bus/usb/003/%03d" % device, "r+b", buffering=0) as usb:
            stage = "USB negotiation"
            period, maximum = p.negotiate(usb.fileno(), size, choices)
            stage = "frame delivery"
            started = time.monotonic()

            def check(event):
                require(p.identify() == device, "Camera changed")
                if cam.poll() is not None or api.rtc_processes() != listeners:
                    raise api.CaptureLost("Camera or WebRTC changed")
                publish(dict(event, since=started, device=device, owner=os.getpid(),
                             camera=cam.pid, rtc=next(iter(listeners))))

            with health_worker(check) as report:
                try:
                    try:
                        api.sample(usb.fileno(), period, maximum, consumer.deliver,
                                   continuous=True, report=report, raw_frames=True)
                    except (RuntimeError, OSError) as error:
                        # A dead consumer can close its socket before the next
                        # health check. Never retry an unrelated USB error.
                        if (isinstance(error, api.TimingError) or p.STOP or
                                not isinstance(cam.poll(), int) or p.identify() != device):
                            raise
                        raise api.CaptureLost("cam_app exited during pacing") from error
                except api.TimingError as exc:
                    if isinstance(exc, api.CaptureLost):
                        exc.delivered = consumer.count
                    # Keep the verified PID and start tick in memory for this
                    # handoff only, including sessions started from the menu.
                    exc.pacing_listener = listeners
                    # A supervised listener can exit with this stack and be
                    # replaced by firmware before the driver is rebound.
                    with contextlib.suppress(OSError, ValueError, IndexError):
                        exc.handoff_started = api.boot_time()
                    exc.protected_restart = protected_restart()
                    raise


def protected_restart():
    return CODE_RESTART.is_file() or (SAVE_LOCK.is_dir() and SAVE_ARMED.is_file())


def restart_ready():
    # The intermediate host can be ready before FIRMWARE_RESTART. The
    # installer clears its marker only after the final reset succeeds.
    if CODE_RESTART.exists() or SAVE_LOCK.exists() or SAVE_ARMED.exists():
        return False
    url = ("http://127.0.0.1:7125/printer/objects/query?"
           "webhooks=state&motor_control=motor_ready")
    try:
        with p.urlopen(url, timeout=2) as response:
            status = json.load(response)["result"]["status"]
        return (status["webhooks"]["state"] == "ready" and
                status["motor_control"]["motor_ready"] is True)
    except (OSError, ValueError, KeyError, TypeError):
        return False


def wait_for_restart():
    """Leave stock video running through both stages of a protected restart."""
    global stage
    stage = "waiting for Klipper and motors after restart"
    until = time.monotonic() + SAVE_TIMEOUT
    ready = 0
    with SAVE_WAIT.open("x") as marker:
        marker.write(str(os.getpid()))
    try:
        while not p.STOP and time.monotonic() < until:
            ready = ready + 1 if restart_ready() else 0
            if ready == 3 and not p.STOP:
                return
            time.sleep(2)
        require(not p.STOP, "Cancelled while waiting for Klipper restart")
        raise RuntimeError("Timed out waiting for Klipper restart and motor readiness")
    finally:
        SAVE_WAIT.unlink(missing_ok=True)


def run(api, boot):
    global stage
    import fcntl
    for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
        signal.signal(sig, p.cancel)
    with LOCK.open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        FAILURE.unlink(missing_ok=True)
        SAVE_WAIT.unlink(missing_ok=True)
        retry = ordinary_retry_used = timeout_retry_used = False
        while True:
            try:
                return run_once(api, boot, retry=retry)
            except api.TimingError as exc:
                # Only retry after a verified stock rebind. A camera that
                # goes silent on a retry gets one more clean handoff (RC1).
                if p.STOP or api.PENDING.exists():
                    raise
                timeout = isinstance(exc, api.FrameTimeout)
                if not retry and exc.delivered < 60 and (timeout or isinstance(exc, api.CaptureLost)):
                    raise  # Initial activation still belongs to the installer.
                if exc.delivered >= 900:
                    ordinary_retry_used = timeout_retry_used = False
                if not exc.protected_restart:
                    if ordinary_retry_used:
                        if not timeout or timeout_retry_used:
                            print("Pacing retries exhausted. Stock video verified and left running.",
                                  flush=True)
                            raise
                        timeout_retry_used = True
                    ordinary_retry_used = True
            stage = "stock verification before automatic retry"
            api.guard(require_idle=False)
            api.verify_stock(allow_viewers=True)
            require(not p.STOP, "Cancelled before automatic retry")
            print("Stock video verified. Restarting chamber pacing.", flush=True)
            retry = True


def run_once(api, boot, *, retry=False):
    global stage
    # Use fresh adapter files and repeat hardware checks on every handoff.
    with tempfile.TemporaryDirectory(prefix="k2-pacing-", dir="/tmp") as tmp:
        stage = "camera firmware checks"
        directory = Path(tmp)
        library = directory / "capture.so"
        library.write_bytes(adapter())
        firmware()
        stage = "adapter self-test before camera release"
        adapter_check(directory, library)
        stage = "stock camera checks"
        until = time.monotonic() + (150 if boot and not retry else 0)
        while True:
            try:
                device, tasks, size, choices = api.preflight(allow_viewers=True, retry=retry)
                break
            except (OSError, RuntimeError, KeyError, ValueError):
                if p.STOP or time.monotonic() >= until:
                    raise
                time.sleep(3)
        api.guard(require_idle=not retry)
        require(p.stock() == tasks and p.identify() == device and not p.STOP, "Camera changed")
        api.check_listeners([int(tasks[1].name)], allow_viewers=True)
        with api.tracked_release(device):
            try:
                stage = "stock camera release"
                (p.UVC / "unbind").write_text(p.BIND_ID)
                p.wait_removed(tasks)
                stage = "printer health after release"
                api.guard(require_idle=not retry)
                capture(api, device, size, choices, directory, library, retry=retry)
            except Exception as exc:
                if not p.STOP:
                    log_failure(exc)
                raise
            finally:
                stage = "stock recovery"
                HEALTH.unlink(missing_ok=True)


def show_queue_recoveries(record):
    if "resyncs" in record:
        print("In-place pacing recoveries:", record["resyncs"])
    if "confirmed_triples" in record:
        print("Pairs confirmed late: %d, confirmed triples: %d" %
              (record["late_idle_pairs"], record["confirmed_triples"]))


def action(name, api):
    if name == "run":
        return run(api, sys.argv[2:] == ["boot"])
    if name == "live":
        first = health()
        if not first:
            return api.performance()
        before = p.system()
        time.sleep(5)
        after = p.system()
        last = health()
        require(last and last["since"] == first["since"] and last["frames"] > first["frames"],
                "Pacing stopped or restarted")
        print("Paced %.2f fps, %d frames over %.1f min" %
              ((last["frames"] - first["frames"]) / (last["at"] - first["at"]),
               last["frames"], (last["at"] - last["since"])/60))
        if "late" in last:
            print("Since startup: %d late frames, longest gap %.1f ms, slowest delivery %.1f ms" %
                  (last["late"], last["max_gap_ms"], last["max_delivery_ms"]))
        if "confirmed_boundaries" in last:
            print("Frame boundaries confirmed after empty headers: %d" %
                  last["confirmed_boundaries"])
        if last.get("reader") == "hybrid":
            print("Hybrid pacing, 2 ms polling. Extra frames read: %d, peak queued: %d" %
                  (last["extra_frames"], last["peak_queue"]))
        # A newly updated menu may still be reading the previous worker.
        if "extended_checks" in last:
            print("Queue checks spanning a new frame interval: %d" % last["extended_checks"])
        if "rapid_recoveries" in last:
            print("Rapid two-frame recoveries after late reads: %d" % last["rapid_recoveries"])
        if "confirmed_pairs" in last:
            print("Queued pairs confirmed by an idle header: %d" % last["confirmed_pairs"])
        show_queue_recoveries(last)
        if "cadence_empty" in last:
            print("Cadence adjustments: %d after empty reads, %d after sustained delay" %
                  (last["cadence_empty"], last["cadence_lag"]))
            print("Largest read delay %.1f ms, peak extra frames queued %d" %
                  (last["max_read_lag_ms"], last["peak_queue"]))
        if "early_reads" in last:
            print("Early queue reads: %d, paired gaps with idle responses: %d" %
                  (last["early_reads"], last["paired_gaps"]))
        p.resources(before, after)
        return
    if name == "verify-stock":
        api.verify_stock(allow_viewers=True)
        return
    if name == "safe-stop":
        api.guard()
        api.check_listeners(api.rtc_processes(), allow_viewers=True)
        return
    firmware()
    adapter()
    if health():
        p.camera_compatibility()
        p.check_mapping(p.identify())
        if name == "validate":
            api.guard()
            listeners = api.rtc_processes()
            require(len(listeners) == 1, "Unexpected WebRTC process count")
            api.check_listeners(listeners, allow_viewers=True)
    elif name == "validate":
        api.preflight(allow_viewers=True)
    elif name == "eligible" and api.PENDING.exists():
        # A dead cam_app is exactly what the updater must be able to fix.
        # Check compatibility here, then verify frames under the recovery lock.
        device = p.identify()
        api.recovery_record(device)
        p.camera_compatibility()
        if (p.CONTROL / "driver").exists():
            p.stock_hardware()
    else:
        p.check(require_idle=False)
