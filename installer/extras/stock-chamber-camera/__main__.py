"""K2 chamber camera service and offline development diagnostics."""
from collections import deque, namedtuple
import contextlib
import json
import os
from pathlib import Path
import select
import signal
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time

import chamber_usb as p

require = p.require
HEADER = struct.Struct("!4sIIIdd")  # tag, sequence, raw PTS, bytes, start, EOF
LIMIT = 1024 * 1024
SECONDS = 120
PENDING = Path("/var/run/k2-chamber-pacing.pending")
HeldFrame = namedtuple("HeldFrame", "buffer size number pts start eof")


class TimingError(RuntimeError):
    """Host timing failure with continuous camera timestamps and frame IDs."""
    pacing_listener = None
    handoff_started = None
    protected_restart = False
    delivered = 0


class CaptureLost(TimingError):
    """A paced camera or listener exited after startup."""


class FrameTimeout(TimingError):
    """USB reads completed but the camera did not start a new frame."""


def require_timing(ok, message):
    if not ok:
        raise TimingError(message)


class Stream:
    """Validate camera frames and keep continuous reads on the camera cadence."""
    def __init__(self, maximum, period, sink, continuous=False, raw_frames=False):
        self.counts = p.Payloads(maximum, period, True, continuous)
        self.frame = bytearray()
        self.frame_size = 0
        self.raw_frames = raw_frames
        self.sink = sink
        self.last_pts = self.first_time = None
        self.elapsed_pts = self.peak_lag = self.peak_lead = 0
        self.queued = self.peak_queue = 0
        self.held_eof = None
        self.held = []
        self.resyncing = False
        self.resyncs = self.last_resync = 0
        self.confirmed_pairs = 0
        self.late_idle_pairs = self.confirmed_triples = 0
        self.recent = deque(maxlen=8)  # USB metadata only, never retain video here
        self.frame_times = deque(maxlen=8)
        self.previous_empty = 0
        self.delivered = 0
        self.continuous = continuous
        self.late = 0
        self.sink_ms = self.max_sink_ms = 0
        self.full_blocks = False
        self.pending_boundary = False
        self.confirmed_boundaries = 0

    def check_boundary(self, buf, n, now):
        """Resolve the STD-9613V2 header-only FID toggle after full payloads."""
        c = self.counts
        flags = buf[1]
        fid = flags & 1
        stamp = struct.unpack_from("<I", buf, 2)[0] if buf[0] == 12 else None
        if self.pending_boundary:
            require(now - c.start < 1.7*c.period, "Timed out confirming empty FID toggle")
        if c.start is None:
            self.full_blocks = True
        elif (self.full_blocks and n == 12 and n < len(buf) and buf[0] == 12
              and flags == (0x8c | (1-c.fid)) and stamp == c.frame_pts):
            # No EOF bit. Do not emit, discard or append to the frame yet.
            self.pending_boundary = True
            c.reads += 1
            c.empty += 1
            self.recent.append((round(now, 6), n, flags, stamp, c.fid, c.size, int(c.check_queue)))
            return True
        elif self.pending_boundary:
            require(stamp is not None and flags & 0xfc == 0x8c,
                    "Unexpected header after empty FID toggle")
            if fid == c.fid:
                # The old frame continued or supplied its explicit EOF.
                require(stamp == c.frame_pts, "Timestamp changed within pending frame")
                if n > 12 or flags & 2:
                    self.pending_boundary = False
            else:
                # A new data-bearing payload must confirm the switch. Keep
                # this payload out of the old frame and parse it exactly once.
                step = (stamp - c.frame_pts) & 0xffffffff
                require(n > 12 and 65000 <= step <= 68000,
                        "Unconfirmed frame boundary after empty FID toggle")
                checking = c.check_queue
                delay = c.finish(now)
                self.deliver(now, checking, delay)
                self.confirmed_boundaries += 1
                self.pending_boundary = False
                # The empty header already established an idle queue boundary.
                c.check_queue = False
                self.queued = 0
                self.full_blocks = True
        if n > buf[0]:
            self.full_blocks = (self.full_blocks and n == c.maximum == 5120 and
                                stamp is not None and flags == (0x8c | fid) and
                                (c.start is None or stamp == c.frame_pts))
        return False

    def probe_queue(self, buf, n, now):
        """Validate the read after a held EOF. Return True for a late pair."""
        c = self.counts
        require(2 <= n < len(buf) and 2 <= buf[0] <= n and not buf[1] & 64,
                "Invalid header after queued frames")
        # Every deadline runs from the second queued frame, including
        # catch-up. Never extend it on the arrival of another payload.
        start = self.held[0].start if self.held else c.last_start
        on_time = now < start + .3*c.period
        if not self.held and on_time and n == buf[0]:
            return False
        expected = 0x8c | (1-c.fids[-1])
        if buf[0] == 12 and buf[1] in (expected, expected | 2):
            stamp = struct.unpack_from("<I", buf, 2)[0]
            idle = n == 12 and buf[1] == expected and stamp == self.last_pts
            if idle and now < start + .5*c.period and now < self.held_eof + .1*c.period:
                return not self.held
            step = (stamp - self.last_pts) & 0xffffffff
            # A small H.264 picture can fit in one UVC payload. Require
            # explicit EOF and room for a start code, NAL header and data.
            # feed() still holds it until the queue is confirmed idle.
            single = buf[1] == (expected | 2) and n >= 12 + 5
            full_start = buf[1] == expected and n == c.maximum
            next_frame = c.maximum == 5120 and (single or full_start) and 65000 <= step <= 68000
            # An established live feed can catch up without dropping H.264
            # frames or restarting USB, cam_app or the viewer.
            can_resync = (self.raw_frames and self.delivered - self.last_resync >= 60
                          and now < start + c.period)
            if idle and can_resync:
                self.resyncing = True
                return False
            normal_third = not self.held and on_time
            if next_frame and (normal_third or (can_resync and len(self.held) < 2)):
                self.resyncing = not normal_third
                self.held.append(HeldFrame(self.frame, self.frame_size, c.frames,
                                           self.last_pts, c.last_start, self.held_eof))
                self.held_eof = None
                self.frame, self.frame_size = bytearray(), 0
                return False
        raise TimingError(self.queue_failure(buf, n, now, now-start, not on_time))

    def feed(self, buf, n, now):
        c = self.counts
        require(0 <= n <= len(buf) and c.length + n <= c.maximum, "USB overrun")
        late_pair = False
        if self.held_eof is not None:
            late_pair = self.probe_queue(buf, n, now)
        elif self.held:
            budget = c.period if self.resyncing else .5*c.period
            require_timing(now < self.held[0].start + budget,
                           "Timed out reading queued frame")
            require(12 < n < len(buf) and buf[0] == 12 and
                    buf[1] in (0x8c | c.fid, 0x8e | c.fid) and
                    struct.unpack_from("<I", buf, 2)[0] == c.frame_pts,
                    "Invalid queued frame payload")
        offset = 0
        if not c.length and n:
            offset = buf[0]
            require(2 <= offset <= n and (not buf[1] & 4 or offset >= 6),
                    "Truncated header")
            if self.continuous and self.check_boundary(buf, n, now):
                return .001
        end = self.frame_size + n - offset
        require(end <= LIMIT, "Frame too large")
        if n > offset:
            # Keep capacity at the largest frame seen. Avoid bytearray slice
            # assignment's temporary payload copy on the steady-state path.
            if end > len(self.frame):
                self.frame.extend(bytes(end - len(self.frame)))
            memoryview(self.frame)[self.frame_size:end] = memoryview(buf)[offset:n]
            self.frame_size = end
        before, checking = c.frames, c.check_queue
        old_fid, partial = c.fid, c.size
        delay = c.feed(buf, n, now)
        self.recent.append((round(now, 6), n, c.flags, getattr(c, "timestamp", None),
                            old_fid, partial, int(checking)))
        if c.invalid or c.errors or c.missing:
            raise RuntimeError("UVC stop " + json.dumps(dict(
                delivered=self.delivered, reads=c.reads, empty=c.empty,
                invalid_header=c.invalid, device_error=c.errors,
                fid_change_before_eof=c.missing, last_pts=self.last_pts,
                extra_queued=c.extra_frames, recent=list(self.recent))))
        if c.frames != before:
            delay = self.deliver(now, checking, delay)
        elif self.held_eof is not None and not c.check_queue:
            for frame in self.held:
                self.write_frame(*frame)
            self.publish(self.held_eof)
            self.held_eof = None
            if self.resyncing:
                self.resyncs += 1
                self.last_resync = self.delivered
                self.resyncing = False
            elif self.held:
                self.confirmed_triples += 1
            else:
                self.confirmed_pairs += 1
                self.late_idle_pairs += int(late_pair)
            for frame in self.held:
                if len(frame.buffer) > len(self.frame):
                    self.frame = frame.buffer
            self.held.clear()
        if not c.check_queue:
            self.queued = 0
        return delay

    def queue_failure(self, buf, n, now, age, late):
        """Describe the failed read before it enters the frame history."""
        c = self.counts
        flags = buf[1]
        step = "n/a"
        # Never interpret payload or leftover USB buffer bytes as a timestamp.
        if flags & 4 and buf[0] >= 6:
            stamp = struct.unpack_from("<I", buf, 2)[0]
            step = (stamp - self.last_pts) & 0xffffffff
        return ("No immediate idle header after %s queued frames at frame %d | "
                "next=%s n=%d header=%d flags=%02x step_us=%s toggle=%d "
                "EOF_ms=%.2f probe_ms=%.2f age_ms=%.2f late=%d at=%.6f" %
                (("two", "three", "four")[len(self.held)], c.frames,
                 "payload" if n > buf[0] else "idle", n, buf[0], flags,
                 step, (flags & 1) != c.fids[-1], (self.held_eof - c.last_start)*1000,
                 (now - self.held_eof)*1000, age*1000, late, now))

    def timing_summary(self):
        """Format the bounded history only if capture fails."""
        if not self.frame_times:
            return ""
        rows = " ".join("%.1f/%.1f/%d/%d/%d" % row for row in self.frame_times)
        return (" | Recent frames (gap/previous delivery ms, "
                "PTS step us, empty count, queue depth): " + rows)

    def deliver(self, now, checking, delay):
        c = self.counts
        pts = c.pts[-1]
        require(pts is not None and self.frame_size, "Missing timestamp or data")
        gap = step = 0
        if self.last_pts is None:
            self.first_time = c.last_start
        else:
            step = (pts - self.last_pts) & 0xffffffff
            require(65000 <= step <= 68000 and c.fids[-1] != c.fids[-2],
                    "Timestamp gap or repeated FID")
            gap = c.last_start - c.times[-2]
        self.last_pts = pts
        self.queued = self.queued + 1 if checking else 0
        self.peak_queue = max(self.peak_queue, self.queued)

        if self.continuous:
            self.frame_times.append((gap*1000, self.sink_ms, step,
                                     c.empty-self.previous_empty, self.queued))
            self.previous_empty = c.empty
            # A late host read alone does not establish frame loss. Every
            # completed frame already requests an immediate queue probe.
            if gap >= 1.7*c.period:
                self.late += 1
            if self.queued >= 2:
                # Hold until idle. A pending FID change already has another
                # payload and cannot be used to confirm an explicit EOF.
                require_timing(not self.pending_boundary,
                               "Ambiguous boundary after two queued frames")
                self.held_eof = now
                return 0
        else:
            # Keep the original strict clock and queue bounds for the
            # short diagnostic reader and its external decoder.
            self.elapsed_pts += step
            skew = c.last_start - self.first_time - self.elapsed_pts / 1e6
            self.peak_lag = max(self.peak_lag, skew)
            self.peak_lead = max(self.peak_lead, -skew)
            require(gap < 1.7*c.period, "Frame gap at frame %d" % c.frames)
            require(self.queued <= 1, "Excess queued frames at frame %d" % c.frames)
            require(abs(skew) < 1.7*c.period, "Camera clock drift or backlog")
        self.publish(now)
        return delay

    def publish(self, now):
        c = self.counts
        self.write_frame(self.frame, self.frame_size, c.frames, self.last_pts, c.last_start, now)
        self.frame_size = 0

    def write_frame(self, buffer, size, number, pts, start_time, eof):
        # Only the synchronous camera adapter borrows this view. Diagnostic
        # clients keep their independently owned, timestamped K2CF records.
        with memoryview(buffer)[:size] as payload:
            record = payload if self.raw_frames else HEADER.pack(
                b"K2CF", number, pts, size, start_time, eof) + payload
            if self.continuous:
                start = time.monotonic()
                self.sink(record)
                self.sink_ms = (time.monotonic() - start)*1000
                self.max_sink_ms = max(self.max_sink_ms, self.sink_ms)
            else:
                self.sink(record)
        self.delivered += 1


def send(fd, data):
    remaining = memoryview(data)
    until = time.monotonic() + .25
    while remaining:
        wait = until - time.monotonic()
        require(not p.STOP and wait > 0 and select.select([], [fd], [], wait)[1],
                "Decoder connection blocked")
        try:
            n = os.write(fd, remaining)
        except BlockingIOError:
            continue
        require(n > 0, "Decoder connection closed")
        remaining = remaining[n:]


def guard(recovering=False, *, require_idle=True):
    require(recovering or not p.STOP, "Cancelled")
    if require_idle:
        p.idle()
    with p.urlopen("http://127.0.0.1:7125/server/info", timeout=2) as response:
        info = json.load(response)["result"]
    require(info["klippy_state"] == "ready", "Klipper is not ready")
    # A Moonraker client can be a status poller. Check actual WebRTC sockets
    # separately before interrupting a viewer or retiring a duplicate.
    require(not info["warnings"], "Check Moonraker warnings")
    require(not info["failed_components"], "Check failed Moonraker components")


def monitor(done):
    try:
        while not done.wait(3):
            guard()
    except Exception:
        p.cancel()


def sample(fd, period, maximum, sink, continuous=False, report=None, raw_frames=False):
    require(maximum == 5120, "Payload negotiation changed")
    stream = Stream(maximum, period, sink, continuous, raw_frames)
    with p.mapped_reader(fd) as (read, buf):
        return _sample(read, buf, stream, report)


def _sample(read, buf, stream, report):
    c = stream.counts
    continuous, period, maximum = stream.continuous, c.period, c.maximum
    before = None if continuous else p.system()
    startup = p.drain(read, buf, period, maximum)
    reported = 0
    align = time.monotonic()
    while True:
        n = read()
        now = time.monotonic()
        try:
            if continuous:
                # Check the previous start before a new frame can hide a stall.
                if now - (c.last_start or align) >= .45:
                    raise FrameTimeout("Camera stopped producing frames")
            pause = stream.feed(buf, n, now)
        except RuntimeError as exc:
            if continuous:
                # Preserve timeouts even during a recovery handoff so the
                # service can clean up its listener and bound the next retry.
                failure = RuntimeError
                if isinstance(exc, FrameTimeout):
                    failure = FrameTimeout
                elif isinstance(exc, TimingError) and stream.delivered >= 60:
                    failure = TimingError
                error = failure(str(exc) + stream.timing_summary())
                if isinstance(error, TimingError):
                    error.delivered = stream.delivered
                raise error from exc
            raise
        if continuous:
            if (report and stream.delivered >= reported + 15
                    and stream.held_eof is None and not stream.held):
                report(stream)
                reported = stream.delivered
            if c.frames == 0:
                pause = min(pause, .0005)
        elif c.frames:
            if not c.start and not c.length and c.frames % 300 == 0 and c.frames != reported:
                print("Paced frames delivered: %d" % c.frames, flush=True)
                reported = c.frames
            age = now - stream.first_time
            require(age < SECONDS + 1 and now - c.last_start < .22,
                    "Stalled stream")
            if age >= SECONDS and not c.start and not c.length:
                break
        else:
            require(now - align < .3, "No initial frame")
            pause = min(pause, .0005)
        if pause:
            time.sleep(max(0, now + pause - time.monotonic()))
    queued = p.drain(read, buf, period, maximum)
    after = p.system()
    print("Paced %.2f fps, %.1f empty responses/s" % (c.frames/age, c.empty/age))
    print(json.dumps(dict(frames=c.frames, elapsed=age, bytes=c.data, max_size=c.max_size,
          gap_ms=c.max_gap*1000, lag_ms=stream.peak_lag*1000, lead_ms=stream.peak_lead*1000,
          checks=c.checks, extra_frames=c.extra_frames, peak_extra=stream.peak_queue,
          startup=startup, final_queue=queued, reads=c.reads, empty=c.empty, zero=c.zero)),
          flush=True)
    p.resources(before, after)
    require(c.valid(age) and queued <= 1 and not stream.frame_size and not p.STOP,
            "Invalid final queue, timing or frame")
    return c.frames


def recovery_peer(channel, device):
    """EOF before confirmation means the owner died or failed its own restoration."""
    channel.sendall(b"R")
    if channel.recv(1) != b"V":
        p.restore(device)


@contextlib.contextmanager
def protected_release(device):
    # Fork before starting any threads and before opening usbfs. The child inherits
    # the advisory lock but cannot keep a camera handle or SSH channel open.
    parent, child = socket.socketpair()
    pid = os.fork()
    if not pid:
        result = 1
        try:
            parent.close()
            os.setsid()
            with open(os.devnull, "r+b", buffering=0) as null:
                for fd in (0, 1, 2):
                    os.dup2(null.fileno(), fd)
            recovery_peer(child, device)
            result = 0
        finally:
            os._exit(result)
    child.close()
    verified = []
    try:
        parent.settimeout(3)
        require(parent.recv(1) == b"R", "Recovery helper not ready")
        try:
            yield verified
        finally:
            restore_stock(device)
            verified.append(device)
            parent.sendall(b"V")
    finally:
        parent.close()
        _, status = os.waitpid(pid, 0)
        require(status == 0, "Recovery helper failed, verify stock manually")


def verify_unique(stock, processes):
    for exe, task in zip((p.CAM, p.RTC), stock):
        found = sorted(pid for pid, program in processes.items() if program == exe)
        require(found == [int(task.name)], "Check %s process ownership: %s" % (exe, found))


def _camera_snapshot():
    processes = {}
    listeners = {}
    for task in Path("/proc").iterdir():
        if task.name.isdigit():
            try:
                program = os.readlink(task / "exe")
                if program == p.RTC:
                    fields = (task / "stat").read_text().rsplit(")", 1)[1].split()
                    listeners[int(task.name)] = int(fields[19])
                if program == p.CAM or program == p.RTC:
                    processes[int(task.name)] = program
            except (FileNotFoundError, ProcessLookupError):
                continue
    return processes, listeners


def camera_snapshot():
    # A denied PID may itself be a listener. Retry the entire scan so we
    # never combine stale identities or treat a partial result as empty.
    for delay in (.02, .08):
        try:
            return _camera_snapshot()
        except PermissionError:
            time.sleep(delay)
    return _camera_snapshot()


def unique_stock(*, require_listener=False):
    stock = p.stock()
    processes, listeners = camera_snapshot()
    verify_unique(stock, processes)
    if require_listener:
        check_listeners(listeners, allow_viewers=True)


def rtc_processes():
    _, listeners = camera_snapshot()
    return listeners


def recovery_record(device):
    """Read the boot-local handoff record without requiring a running camera."""
    require(not PENDING.is_symlink(), "Unexpected recovery link")
    receipt = json.loads(PENDING.read_text())
    during = {}
    since = None
    if isinstance(receipt, dict):
        receipt, since = receipt["device"], receipt["rebind"]
        require(type(since) in (int, float) and since > 0, "Invalid recovery time")
    elif isinstance(receipt, list):
        receipt, pid, start = receipt
        require(type(pid) is int and pid > 1 and type(start) is int and start > 0,
                "Invalid WebRTC recovery identity")
        during[pid] = start
    require(type(receipt) is int and receipt == device,
            "Camera changed since the test. Check the camera manually.")
    return during, since


def check_repair_device(device):
    import service
    service.firmware()
    p.camera_compatibility()
    recovery_record(device)
    require(p.identify() == device, "Camera changed during stock repair")
    p.stock_hardware()
    require(Path("/tmp/.video_3-1:1.0").read_text().strip() == str(p.LINK),
            "Stock hotplug tracking missing")


def repair_process(device, exe, pid_file, args):
    # Never ask hotplug to remove a stale PID. Its stop path signals by
    # number. Repair only a dead entry, after the normal startup grace period.
    require(not pid_file.is_symlink() and pid_file.is_file(), "Unexpected camera PID file")
    original = pid_file.read_bytes()
    old = int(original)
    require(old > 1, "Invalid stock PID")
    if (Path("/proc") / str(old)).exists():
        p.stock_task(exe, old)
        return False

    def candidates():
        check_repair_device(device)
        processes, listeners = camera_snapshot()
        require(not pid_file.is_symlink() and pid_file.read_bytes() == original and
                not (Path("/proc") / str(old)).exists(), "Stock PID changed during repair")
        return [pid for pid, program in processes.items() if program == exe], listeners

    matches, listeners = candidates()
    require(len(matches) <= 1, "Ambiguous stock process ownership for " + exe)
    if not matches:
        # Match auto_uvc.sh's main-video0 launch exactly. Invoking the whole
        # add handler would also start a second listener on port 8000.
        command = ["start-stop-daemon", "-S", "-b", "-m", "-p", str(pid_file), "--exec", exe]
        if args:
            command.extend(["--", *args])
        subprocess.run(command, check=True, timeout=5)
        print("Restarted missing stock process", exe, flush=True)
        return True

    # Firmware already relaunched the process. Adopt only a unique, stable
    # stock process with the exact arguments and device or listener.
    pid, = matches

    def validate():
        task = p.stock_task(exe, pid)
        fields = (task / "stat").read_text().rsplit(")", 1)[1].split()
        require(fields[1] == "1" and (task / "cmdline").read_bytes() ==
                b"\0".join(map(os.fsencode, (exe, *args))) + b"\0",
                "Unexpected replacement process")
        if exe == p.RTC:
            check_listeners(listeners, allow_viewers=True)
        return int(fields[19])

    start = validate()
    out = tempfile.NamedTemporaryFile(dir=pid_file.parent, delete=False)
    temp = Path(out.name)
    try:
        with out:
            out.write(("%d\n" % pid).encode())
        require(candidates() == (matches, listeners) and validate() == start,
                "Stock process changed during repair")
        os.replace(temp, pid_file)
    finally:
        temp.unlink(missing_ok=True)
    print("Verified replacement stock process", exe, pid, flush=True)
    return True


def restore_stock(device):
    # Only the lock owner repairs PID files. The independent emergency helper
    # may bind the driver, but never launches processes or edits PID files.
    try:
        p.restore(device)
    except p.StockUnavailable:
        check_repair_device(device)
        repaired = repair_process(device, p.CAM, p.CAM_PID, p.CAM_ARGS)
        listener = repair_process(device, p.RTC, p.RTC_PID, ())
        if not (repaired or listener):
            raise
        p.restore(device)


def check_listeners(tasks, *, allow_viewers=False, retained=None):
    # Automatic handoffs can restart video. Only the service socket counts as proof
    # of ownership, even when the same process listens on additional ports.
    owners = set()
    for pid in tasks:
        fds = Path("/proc") / str(pid) / "fd"
        try:
            ids = {os.readlink(f) for f in fds.iterdir()}
        except OSError as exc:
            raise RuntimeError("WebRTC changed during the check") from exc
        found = set()
        ports = set()
        for proto in ("tcp", "tcp6", "udp", "udp6"):
            table = Path("/proc/net") / proto
            if not table.exists():
                continue
            for line in table.read_text().splitlines()[1:]:
                fields = line.split()
                if "socket:[%s]" % fields[9] not in ids:
                    continue
                if proto.startswith("tcp") and fields[3] == "0A":
                    port = int(fields[1].split(":")[1], 16)
                    ports.add(port)
                    if port == 8000:
                        found.add(fields[9])
                        continue
                require(allow_viewers or pid == retained,
                        "Close all camera viewers and wait for WebRTC to disconnect")
        require(len(found) == 1 and not owners.intersection(found),
                "Unexpected WebRTC listener for PID %d: expected one distinct TCP 8000 "
                "socket, found %d, listening ports %s" % (pid, len(found), sorted(ports)))
        owners.update(found)


def boot_time():
    return float(Path("/proc/uptime").read_text().split()[0])


def late_duplicate(tasks, managed, since, empty_snapshot=False, *, handoff_started=None):
    """Recognize a second stock launch in the camera hotplug startup window."""
    cam, rtc = managed
    stock = int(rtc.name)
    require(len(tasks) == 2 and stock in tasks, "Cannot identify the stock listener")
    extra, = set(tasks) - {stock}
    for pid in tasks:
        task = Path("/proc") / str(pid)
        fields = (task / "stat").read_text().rsplit(")", 1)[1].split()
        require(fields[1] == "1" and int(fields[19]) == tasks[pid] and
                (task / "cmdline").read_bytes() == os.fsencode(p.RTC) + b"\0",
                "Unexpected WebRTC process or arguments")
    hz = os.sysconf("SC_CLK_TCK")
    started = int((cam / "stat").read_text().rsplit(")", 1)[1].split()[19])
    # A recorded empty listener set immediately before rebind allows the
    # independent launcher to race cam_app. A legacy device-only receipt
    # cannot prove that, so it still requires the stricter original order.
    first_tick = round(since * hz)
    lower = first_tick if empty_snapshot else started + 1
    if handoff_started is not None:
        # The original listener disappeared while the capture stack closed.
        # Exclude pre-existing processes, even ones born in the same tick.
        lower = round(handoff_started * hz) + 1
        require(0 <= since - handoff_started <= 8 and
                tasks[extra] <= first_tick <= started,
                "WebRTC replacement outside the camera handoff")
    original_camera = ((not empty_snapshot or started >= first_tick) and
                       since - .1 <= started/hz <= since + 15 and
                       started < tasks[stock] <= started + 3*hz and
                       lower <= tasks[extra] < tasks[stock])
    # RC2 lost cam_app after hotplug. Restarting just cam_app leaves both
    # original listeners running, including on a later installer retry.
    # Only an explicitly empty pre-bind scan can date them independently.
    replaced_camera = (empty_snapshot and handoff_started is None and
                       started > tasks[stock] and
                       first_tick < tasks[extra] < tasks[stock] <= first_tick + 15*hz)
    require(original_camera or replaced_camera,
            "Cannot verify listener timing (ticks from rebind: camera %+d, "
            "extra %+d, managed %+d, prior empty check %s)" %
            (started-first_tick, tasks[extra]-first_tick, tasks[stock]-first_tick,
             "yes" if empty_snapshot else "no"))
    if replaced_camera:
        processes, listeners = camera_snapshot()
        cameras = [pid for pid, exe in processes.items() if exe == p.CAM]
        require(cameras == [int(cam.name)] and listeners == tasks,
                "Cannot verify replacement camera and original listeners")
    return {extra: tasks[extra]}


def reconcile(during, since=None, empty_snapshot=False, *, pacing_listener=None,
              handoff_started=None, resume=False):
    """Keep the managed listener and retire only a proven duplicate."""
    current = rtc_processes()
    managed = p.stock()
    stock = int(managed[1].name)
    if set(current) == {stock}:
        return
    # A live recovery has the original identity in memory. An installer
    # resuming an opted-in service must also pass the idle guard.
    reconnect = bool(pacing_listener) or resume
    replacement = bool(pacing_listener) and during != pacing_listener
    if replacement:
        require(not p.STOP and handoff_started is not None and since is not None and
                len(pacing_listener) == 1 and len(during) <= 1 and
                pacing_listener.keys().isdisjoint(current),
                "WebRTC changed since paced capture")
    if replacement or (not during and since is not None):
        import service
        service.firmware()
        p.camera_compatibility()
        duplicate = late_duplicate(current, managed, since, empty_snapshot,
                                   handoff_started=handoff_started if during else None)
        require(not during or duplicate == during, "WebRTC changed during handoff")
        during = duplicate
    require(len(during) == 1 and set(current) == set(during) | {stock} and stock not in during,
            "Unexpected WebRTC ownership after rebind")
    pid, start = next(iter(during.items()))
    require(current[pid] == start < current[stock], "WebRTC identity changed")
    fd = os.pidfd_open(pid)
    try:
        guard(recovering=True, require_idle=resume)
        check_listeners(current, retained=stock, allow_viewers=reconnect and not p.STOP)
        require((Path("/proc") / str(pid) / "cmdline").read_bytes().rstrip(b"\0")
                == os.fsencode(p.RTC), "Unexpected WebRTC arguments")
        require(rtc_processes() == current and p.stock() == managed,
                "WebRTC changed during recovery")
        check_listeners(current, retained=stock, allow_viewers=reconnect and not p.STOP)
        require(not reconnect or not p.STOP, "Cancelled during WebRTC handoff")
        signal.pidfd_send_signal(fd, signal.SIGTERM)
        require(select.select([fd], [], [], 4)[0], "Extra WebRTC listener did not exit")
        print("Retired the verified duplicate WebRTC listener.")
    finally:
        os.close(fd)


@contextlib.contextmanager
def tracked_release(device):
    during = {}
    pacing_listener = None
    handoff_started = None
    since = None
    verified = []
    restart_wait_failed = False
    # Keep a boot-local receipt only while the stock binding needs verification.
    with PENDING.open("x") as receipt:
        receipt.write(str(device))
    try:
        with protected_release(device) as verified:
            try:
                yield
            except TimingError as exc:
                pacing_listener = exc.pacing_listener
                handoff_started = exc.handoff_started
                raise
            finally:
                if not (p.CONTROL / "driver").exists():
                    # Commit the timestamp only if the process scan succeeds.
                    since, during = boot_time(), rtc_processes()
                    if len(during) <= 1:
                        # Keep just the pre-rebind identity for a later idle retry
                        # when a viewer or active print prevents reconciliation.
                        tmp = PENDING.with_suffix(".recovery")
                        with tmp.open("x") as file:
                            if during:
                                json.dump([device, *next(iter(during.items()))], file)
                            else:
                                json.dump({"device": device, "rebind": since}, file)
                        os.replace(tmp, PENDING)
    except TimingError as exc:
        # The independent recovery helper has already restored stock frames.
        # Reconciliation may itself need a healthy Klipper to retire the old
        # listener. Keep the recovery receipt and the original PID identities.
        if verified == [device] and not p.STOP:
            import service
            exc.protected_restart = exc.protected_restart or service.protected_restart()
            if exc.protected_restart or not service.restart_ready():
                try:
                    service.wait_for_restart()
                except Exception:
                    restart_wait_failed = True
                    raise
        raise
    finally:
        try:
            require(verified == [device], "Stock frame recovery unverified")
            if not restart_wait_failed:
                if pacing_listener:
                    require(p.identify() == device, "Camera changed during recovery")
                reconcile(during, since, empty_snapshot=not during and since is not None,
                          pacing_listener=pacing_listener, handoff_started=handoff_started)
            # The last attempt may leave stock running without another
            # pacing preflight. Verify the surviving socket in that case too.
            unique_stock(require_listener=True)
            PENDING.unlink()
        except Exception:
            print("Stock recovery needs inspection. Check camera services before printing.",
                  file=sys.stderr)
            raise


def trial(sink):
    device, pids, size, choices = preflight()
    first = p.uvc_counts(device)
    time.sleep(1)
    last = p.uvc_counts(device)
    require(last[0] > first[0] and last[1] - first[1] > 10000, "Check current stock stream")
    guard()
    require(p.identify() == device and p.stock() == pids and not p.STOP, "Camera changed")
    check_listeners([int(pids[1].name)])
    with tracked_release(device):
        done = threading.Event()
        watcher = threading.Thread(target=monitor, args=(done,), daemon=True)
        watcher.start()
        try:
            require(not p.STOP, "Cancelled before release")
            (p.UVC / "unbind").write_text(p.BIND_ID)
            p.wait_removed(pids)
            guard()
            require(p.identify() == device, "Camera changed during release")
            with open("/dev/bus/usb/003/%03d" % device, "r+b", buffering=0) as usb:
                period, maximum = p.negotiate(usb.fileno(), size, choices)
                count = sample(usb.fileno(), period, maximum, sink)
        finally:
            done.set()
            watcher.join(5)
            require(not watcher.is_alive(), "Idle guard still busy")
    guard()
    print("Verified stock camera recovery after %d frames." % count)
    return count


def preflight(*, allow_viewers=False, retry=False):
    require(not PENDING.exists(), "Restore stock camera operation before another trial")
    device, tasks, size, choices = p.check(require_idle=False) if retry else p.check()
    guard(require_idle=not retry)
    unique_stock()
    check_listeners([int(tasks[1].name)], allow_viewers=allow_viewers)
    require(hasattr(os, "pidfd_open") and hasattr(signal, "pidfd_send_signal"),
            "Python with process descriptor support required for safe recovery")
    fd = os.pidfd_open(os.getpid())
    try:
        signal.pidfd_send_signal(fd, 0)
    finally:
        os.close(fd)
    return device, tasks, size, choices


def verify_stock(*, allow_viewers=False):
    unique_stock()
    device = p.identify()
    listeners = rtc_processes()
    require(len(listeners) == 1, "Expected a single managed listener")
    check_listeners(listeners, allow_viewers=allow_viewers)
    first = p.uvc_counts(device)
    time.sleep(2)
    require(p.identify() == device and p.uvc_counts(device)[0] > first[0], "No stock frames")
    unique_stock()
    require(rtc_processes() == listeners, "WebRTC restarted during verification")
    check_listeners(listeners, allow_viewers=allow_viewers)
    print("Verified one stock WebRTC listener and advancing camera frames.")


def performance():
    p.check_model()
    device = p.identify()
    unique_stock()
    print("Measuring stock chamber camera for five seconds...", flush=True)
    before = p.system()
    start = time.monotonic()
    first = p.uvc_counts(device)
    time.sleep(5)
    last = p.uvc_counts(device)
    elapsed = time.monotonic() - start
    after = p.system()
    require(p.identify() == device and last[0] > first[0] and last[1] >= first[1],
            "Stock counters stalled or reset")
    print("Stock %.2f fps, %.1f empty responses/s" %
          ((last[0]-first[0])/elapsed, (last[1]-first[1])/elapsed))
    p.resources(before, after)


def main():
    args = sys.argv[1:]
    if args in (["run"], ["run", "boot"], ["live"], ["safe-stop"], ["validate"], ["eligible"], ["verify-stock"]):
        import service
        return service.action(args[0], sys.modules[__name__])
    if args == ["diagnose"]:
        import service
        p.check_model()
        tasks = rtc_processes()
        print("WebRTC processes", sorted(tasks))
        paced = service.health()
        if paced:
            require(set(tasks) == {paced["rtc"]}, "Check WebRTC ownership during pacing")
            if paced.get("usb_buffer") == "mapped":
                print("Reusing one mapped USB buffer and a frame buffer")
            if paced.get("reader") == "hybrid":
                print("Hybrid pacing active. Confirmed queued pairs:", paced["confirmed_pairs"])
                service.show_queue_recoveries(paced)
            print("Pacing active. Camera PID %d, frames delivered %d." %
                  (paced["camera"], paced["frames"]))
            return
        stock_ready = False
        try:
            cam, rtc = p.stock()
            print("Stock camera PID", cam.name, "managed WebRTC PID", rtc.name)
            if len(tasks) > 1:
                print("Multiple listeners detected. Restore will check their identities.")
            device = p.identify()
            before = p.uvc_counts(device)
            time.sleep(1)
            frames = p.uvc_counts(device)[0] - before[0]
            print("Stock frames in one second", frames)
            stock_ready = frames > 0 and set(tasks) == {int(rtc.name)} and not PENDING.exists()
        except (OSError, RuntimeError, KeyError, ValueError) as exc:
            print("Stock camera unavailable while pacing or disconnected.", exc)
        try:
            guard()
            check_listeners(tasks, allow_viewers=True)
            print("Idle and listener checks passed. Pacing may reconnect viewers.")
        except (RuntimeError, OSError, KeyError, ValueError) as exc:
            print("Recovery blocked.", exc)
            return
        if stock_ready:
            try:
                service.diagnose_adapter()
            except (OSError, RuntimeError, ValueError) as exc:
                raise RuntimeError("Adapter self-test failed. Leave pacing off. %s" % exc) from exc
        return
    if args == ["compatible"]:
        p.check(require_idle=False)
        return
    if args == ["performance"]:
        performance()
        return
    if args in (["restore"], ["resume"]):
        # Called under the manager's exclusive lock. Never bind an arbitrary
        # disconnected camera when there was no trial during this boot.
        p.check_model()
        guard()
        device = p.identify()
        resume = args == ["resume"]
        if resume:
            import service
            service.firmware()
            p.camera_compatibility()
        if PENDING.exists():
            during, since = recovery_record(device)
            empty_snapshot = since is not None
            # A v1 device-only receipt predates the rebind snapshot. Its
            # boot-local creation time bounds the original short failed start.
            restore_stock(device)
            if during:
                reconcile(during, resume=True)
            elif len(rtc_processes()) > 1:
                if since is None:
                    since = boot_time() - (time.time() - PENDING.stat().st_mtime)
                reconcile({}, since, empty_snapshot=empty_snapshot, resume=True)
            verify_stock(allow_viewers=True)
            PENDING.unlink()
        elif resume:
            verify_stock(allow_viewers=True)
        else:
            unique_stock()
        print("Stock camera services verified.")
        return
    if args == ["check"]:
        preflight()
        print("Camera checks passed. No camera changes.")
        return
    require(args in (["trial", "--idle-confirmed"], ["stream", "--idle-confirmed"]),
            "Use the chamber camera extra menu to start a test")
    import fcntl
    stream = args[0] == "stream"
    require(not stream or not sys.stdout.isatty(), "Stream requires a decoder pipe")
    out = sys.stdout.fileno()
    if stream:
        os.set_blocking(out, False)
    with open("/var/run/k2-chamber-pacing.lock", "a") as lock, contextlib.redirect_stdout(sys.stderr):
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        for sig in (signal.SIGHUP, signal.SIGINT, signal.SIGTERM):
            signal.signal(sig, p.cancel)
        count = trial((lambda data: send(out, data)) if stream else (lambda data: None))
        if stream:
            send(out, HEADER.pack(b"K2CE", count, 0, 0, 0, 0))


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        if sys.argv[1:2] == ["run"] and not p.STOP:
            import service
            service.log_failure(exc)
        raise SystemExit("Chamber camera stopped. %s" % exc)
