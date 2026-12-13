"""Continuous capture for the verified F008 firmware. No printer commands."""
import contextlib
import hashlib
import json
import os
from pathlib import Path
import signal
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
CAM_HASH = "28273d14f09014116165984392123920703ebe42bfd9caaa44918c8be7b7203d"
RTC_HASH = "1d0f55f03e8ef8ce1ba868a0a700a07dc195a2b5b473480cb53e3938c82de8b3"
ADAPTER_HASH = "4ea85c86f53f2cd07a0b74e505994d4230f7428de3ce3d987e5b653b16c7e5e5"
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
                consumer.request()
                parent.settimeout(.4)
                yield cam, consumer


@contextlib.contextmanager
def viewer(api):
    # Stock firmware can launch its own listener during the handoff. Reuse it.
    # Never take ownership of, or send a signal to, an unknown process here.
    with contextlib.ExitStack() as stack:
        until = time.monotonic() + 5
        while not api.rtc_processes() and time.monotonic() < until:
            require(not p.STOP, "Cancelled")
            time.sleep(.2)
        if not api.rtc_processes():
            stack.enter_context(child([p.RTC]))
        until = time.monotonic() + 5
        while True:
            tasks = api.rtc_processes()
            require(len(tasks) <= 1, "Multiple WebRTC processes")
            if tasks:
                try:
                    api.check_listeners(tasks)
                    break
                except RuntimeError:
                    pass
            require(time.monotonic() < until and not p.STOP, "No idle WebRTC listener")
            time.sleep(.2)
        yield tasks


def capture(api, device, size, choices, directory, library):
    global stage
    stage = "cam_app adapter startup"
    with contextlib.ExitStack() as stack:
        cam, consumer = stack.enter_context(camera(directory, library))
        stage = "WebRTC startup"
        listeners = stack.enter_context(viewer(api))
        api.guard()
        require(p.identify() == device, "Camera changed")
        with open("/dev/bus/usb/003/%03d" % device, "r+b", buffering=0) as usb:
            stage = "USB negotiation"
            period, maximum = p.negotiate(usb.fileno(), size, choices)
            stage = "frame delivery"
            started = time.monotonic()

            def deliver(record):
                consumer.deliver(memoryview(record)[api.HEADER.size:])
                count = consumer.count
                if count % 15 == 0:
                    now = time.monotonic()
                    require(cam.poll() is None and api.rtc_processes() == listeners and
                            p.identify() == device, "Camera or WebRTC changed")
                    publish(dict(at=now, since=started, device=device, owner=os.getpid(),
                                 camera=cam.pid, rtc=next(iter(listeners)), frames=count))

            api.sample(usb.fileno(), period, maximum, deliver, continuous=True)


def run(api, boot):
    global stage
    import fcntl
    for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
        signal.signal(sig, p.cancel)
    with LOCK.open("a") as lock, tempfile.TemporaryDirectory(prefix="k2-pacing-", dir="/tmp") as tmp:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        FAILURE.unlink(missing_ok=True)
        directory = Path(tmp)
        library = directory / "capture.so"
        library.write_bytes(adapter())
        firmware()
        # Check the loader first, before interrupting video.
        subprocess.run(["/lib/ld-linux-armhf.so.3", "--list", str(library)],
                       check=True, timeout=5, stdout=subprocess.DEVNULL)
        until = time.monotonic() + (150 if boot else 0)
        while True:
            try:
                device, tasks, size, choices = api.preflight()
                break
            except (OSError, RuntimeError, KeyError, ValueError):
                if p.STOP or time.monotonic() >= until:
                    raise
                time.sleep(3)
        api.guard()
        require(p.stock() == tasks and p.identify() == device and not p.STOP, "Camera changed")
        api.check_listeners([int(tasks[1].name)])
        with api.tracked_release(device):
            try:
                stage = "stock camera release"
                (p.UVC / "unbind").write_text(p.BIND_ID)
                p.wait_removed(tasks)
                stage = "idle check after release"
                api.guard()
                capture(api, device, size, choices, directory, library)
            except Exception as exc:
                if not p.STOP:
                    log_failure(exc)
                raise
            finally:
                stage = "stock recovery"
                HEALTH.unlink(missing_ok=True)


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
        p.resources(before, after)
        return
    if name == "verify-stock":
        api.verify_stock()
        return
    if name == "safe-stop":
        api.guard()
        api.check_listeners(api.rtc_processes())
        return
    firmware()
    adapter()
    if health():
        p.camera_compatibility()
        if name == "validate":
            api.guard()
            listeners = api.rtc_processes()
            require(len(listeners) == 1, "Unexpected WebRTC process count")
            api.check_listeners(listeners)
    elif name == "validate":
        api.preflight()
    else:
        p.check(require_idle=False)
