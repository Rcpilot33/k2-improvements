"""K2 chamber camera service and offline development diagnostics."""
from array import array
from collections import deque
import contextlib
import json
import os
from pathlib import Path
import select
import signal
import socket
import struct
import sys
import threading
import time

import chamber_usb as p

require = p.require
HEADER = struct.Struct("!4sIIIdd")  # tag, sequence, raw PTS, bytes, start, EOF
LIMIT = 1024 * 1024
SECONDS = 120
PENDING = Path("/var/run/k2-chamber-pacing.pending")


class TimingError(RuntimeError):
    """Host timing failure with continuous camera timestamps and frame IDs."""
    pacing_listener = None


def require_timing(ok, message):
    if not ok:
        raise TimingError(message)


class Stream:
    """Validate camera frames and keep continuous reads on the camera cadence."""
    def __init__(self, maximum, period, sink, continuous=False):
        self.counts = p.Payloads(maximum, period, True, continuous)
        self.frame = bytearray()
        self.sink = sink
        self.last_pts = self.first_time = None
        self.anchor = None
        self.elapsed_pts = self.peak_lag = self.peak_lead = 0
        self.queued = self.peak_queue = 0
        self.check_started = None
        self.extended_checks = 0
        self.rapid_recoveries = 0
        self.held_eof = None
        self.confirmed_pairs = 0
        self.early_reads = self.paired_gaps = 0
        self.queue_lead = 0.
        self.last_idle = None
        self.recent = deque(maxlen=8)  # USB metadata only, never retain video here
        self.frame_times = deque(maxlen=8)
        self.previous_empty = 0
        self.delivered = 0
        self.continuous = continuous
        self.last_delay_frame = None
        self.catch_up_by = None
        self.recovery_lead = 0.
        self.recovery_baseline = 0.
        self.late = 0
        self.sink_ms = self.max_sink_ms = 0
        self.full_blocks = False
        self.pending_boundary = False
        self.confirmed_boundaries = 0

    def timing(self, pts_step, skew):
        """Only continuous capture can recover an isolated host scheduling delay."""
        c = self.counts
        gap = c.times[-1] - c.times[-2]
        lead, self.queue_lead = self.queue_lead, 0.
        # A queued frame can arrive almost a period early. Only attribute
        # the next gap to that early read if we actually polled an idle
        # camera near the new frame and it arrived on the original schedule.
        # PTS/FID validation precedes this and the catch-up deadline still applies.
        early_gap = (lead > 0 and gap >= c.period * 1.7 and
                     gap - lead < c.period * 1.7 and
                     abs(c.cadence.offset) < c.period * .3)
        if early_gap and c.last_start - self.last_idle < c.period * .3:
            self.paired_gaps += 1
        elif gap >= c.period * 1.7:
            detail = ("Frame gap %.1f ms at frame %d, camera step %d us, "
                      "previous delivery %.1f ms, late frames %d" %
                      (gap*1000, c.frames, pts_step, self.sink_ms, self.late))
            require_timing(self.continuous and gap < c.period * 2.7 and
                           (self.last_delay_frame is None or c.frames - self.last_delay_frame >= 15),
                           detail)
            self.late += 1
            self.last_delay_frame = c.frames
            self.catch_up_by = c.times[-2] + 3.7*c.period
            # Compare recovery to the camera clock just before the gap.
            # Undo only the measured lead of the drained frame. The 30 s
            # clock can already be offset even when the reader is on time.
            self.recovery_baseline = skew - (gap - pts_step / 1e6) + lead
            if early_gap and abs(skew - self.recovery_baseline) < .3*c.period:
                self.recovery_lead = lead
            # Drain immediately instead of sleeping another full period
            # after a late arrival. Keep the same bounded queue check.
            if not c.check_queue:
                c.check_queue = True
                c.checks += 1
            return True
        if self.catch_up_by is not None:
            # Only credit that lead if BOTH subsequent frames follow idle
            # headers at normal intervals and agree with both clocks. Keep
            # the original deadline for every queued-frame check in deliver().
            if self.recovery_lead and not (
                    self.last_idle > c.times[-2] and
                    max(abs(gap-c.period), abs(c.cadence.offset),
                        abs(skew - self.recovery_baseline)) < .3*c.period):
                self.recovery_lead = 0.
            if c.frames >= self.last_delay_frame + 2:
                require_timing(c.last_start < self.catch_up_by + self.recovery_lead,
                               "Frame gap did not recover within two frames at frame %d" % c.frames)
                self.catch_up_by = None
                self.recovery_lead = 0.
        return False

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

    def feed(self, buf, n, now):
        c = self.counts
        require(0 <= n <= len(buf) and c.length + n <= c.maximum, "USB overrun")
        if self.held_eof is not None:
            # The very next read must prove the queue drained. Never append
            # another payload to the complete frame held in self.frame.
            require(2 <= n < len(buf) and 2 <= buf[0] <= n and not buf[1] & 64,
                    "Invalid header after two queued frames")
            require_timing(n == buf[0] and now - c.last_start < .3*c.period,
                           "No immediate idle header after two queued frames at frame %d" % c.frames)
        offset = 0
        if not c.length and n:
            offset = buf[0]
            require(2 <= offset <= n and (not buf[1] & 4 or offset >= 6),
                    "Truncated header")
            if self.continuous and self.check_boundary(buf, n, now):
                return .001
        require(len(self.frame) + n - offset <= LIMIT, "Frame too large")
        self.frame.extend(memoryview(buf)[offset:n])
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
        elif self.continuous and c.start is None and not c.length and n and n == offset:
            self.last_idle = now
            if self.held_eof is not None:
                self.publish(self.held_eof)
                self.held_eof = None
                self.confirmed_pairs += 1
            if self.queued and not c.check_queue and c.cadence.offset < 0:
                # The queue really drained. Probe again within one period of
                # the early frame instead of sleeping through the next frame.
                # Retain the predicted deadline until we see actual data.
                delay = min(delay, max(0., c.last_start + c.period - now))
                self.queue_lead = min(-c.cadence.offset,
                                      max(0., c.period - (c.times[-1] - c.times[-2])))
                self.early_reads += 1
        if not c.check_queue:
            self.queued = 0
        return delay

    def timing_summary(self):
        """Format the bounded history only if capture fails."""
        if not self.frame_times:
            return ""
        rows = " ".join("%.1f/%.1f/%.1f/%d/%d/%d" % row for row in self.frame_times)
        return (" | Recent frames (offset/skew/previous delivery ms, "
                "PTS step us, empty count, queue depth): " + rows)

    def deliver(self, now, checking, delay):
        c = self.counts
        # timing() clears this deadline when the second recovery frame arrives.
        recovery_deadline = self.catch_up_by
        pts = c.pts[-1]
        require(pts is not None and self.frame, "Missing timestamp or data")
        step = 0
        if self.last_pts is None:
            self.first_time = c.last_start
        else:
            step = (pts - self.last_pts) & 0xffffffff
            require(65000 <= step <= 68000 and c.fids[-1] != c.fids[-2],
                    "Timestamp gap or repeated FID")
            self.elapsed_pts += step
        # The tested camera firmware produced a 66666-tick interval at 15 fps.
        # Anchor on a rolling window so oscillator error cannot accumulate
        # over a long print. Queue and per-frame gap limits stay active.
        if self.anchor is None:
            self.anchor = self.first_time
        skew = c.last_start - self.anchor - self.elapsed_pts / 1e6
        if self.continuous:
            self.frame_times.append((c.cadence.offset*1000, skew*1000, self.sink_ms,
                                     step, c.empty-self.previous_empty,
                                     self.queued + 1 if checking else 0))
            self.previous_empty = c.empty
        late = self.last_pts is not None and self.timing(step, skew)
        if late:
            delay = 0
        self.last_pts = pts
        # Never make an isolated stall the origin of the next clock window.
        if self.elapsed_pts >= 30_000_000 and self.catch_up_by is None and not checking:
            self.anchor, self.elapsed_pts = c.last_start, 0
        self.peak_lag = max(self.peak_lag, skew)
        self.peak_lead = max(self.peak_lead, -skew)
        if checking:
            self.queued += 1
            self.peak_queue = max(self.queued, self.peak_queue)
            if self.queued > 1:
                # The synchronous sink can take long enough for a fresh frame
                # to arrive. Credit at most one full interval since the check
                # opened, measured to the start of this frame, not its EOF.
                elapsed = c.last_start - self.check_started
                # An isolated late read can leave both following frames ready.
                # Only credit the second one in the final period of the 3.7-period
                # recovery window, with the camera clock back within 0.3 periods.
                second = (recovery_deadline is not None and
                          c.frames == self.last_delay_frame + 2)
                recovered = (second and
                             recovery_deadline - c.period <= c.last_start < recovery_deadline and
                             abs(skew) < 0.3 * c.period)
                # A late read may be followed by a pair with the last frame
                # up to one period early. Require an idle read before the
                # delay, two elapsed periods and a new idle header before
                # passing that last frame on. Never extend periodic checks.
                early = (second and not self.pending_boundary and
                         self.last_idle is not None and self.last_idle > recovery_deadline - 3.7*c.period and
                         c.last_start >= recovery_deadline - 1.7*c.period and
                         -c.period < skew < 0 and -c.period < c.cadence.offset < 0)
                require_timing(self.continuous and self.queued == 2 and
                               (elapsed >= c.period or recovered or early),
                               "Excess queued frames at frame %d: count %d in %.1f ms, "
                               "clock skew %.1f ms, previous delivery %.1f ms" %
                               (c.frames, self.queued, elapsed*1000, skew*1000, self.sink_ms))
                if elapsed >= c.period:
                    self.extended_checks += 1
                elif recovered:
                    self.rapid_recoveries += 1
                else:
                    self.held_eof = now
                    return 0
        elif c.check_queue:
            self.check_started = now
        if abs(skew) >= c.period * 1.7:
            # Give a single late read its immediate queue check if the USB
            # queue was idle and the schedule confirms the same delay. The
            # very next frame must pass the original clock limit again.
            require(late and not checking and 0 < self.recovery_baseline < c.period and
                    self.last_idle is not None and self.last_idle > c.times[-2] and
                    abs(skew - self.recovery_baseline - c.cadence.offset) < .3*c.period,
                    "Camera clock drift or backlog")
        self.publish(now)
        return delay

    def publish(self, now):
        c = self.counts
        record = HEADER.pack(b"K2CF", c.frames, self.last_pts, len(self.frame),
                             c.last_start, now) + self.frame
        if self.continuous:
            start = time.monotonic()
            self.sink(record)
            self.sink_ms = (time.monotonic() - start)*1000
            self.max_sink_ms = max(self.max_sink_ms, self.sink_ms)
        else:
            self.sink(record)
        self.delivered += 1
        self.frame.clear()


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


def sample(fd, period, maximum, sink, continuous=False, report=None):
    import fcntl
    require(maximum == 5120, "Payload negotiation changed")
    buf = array("B", bytes(16384))
    msg = bytearray(struct.pack("@IIIP", 0x83, len(buf), 450, buf.buffer_info()[0]))
    request = 0xc0005502 | len(msg) << 16

    def read():
        require(not p.STOP, "Cancelled or idle guard failed")
        return fcntl.ioctl(fd, request, msg, True)

    stream = Stream(maximum, period, sink, continuous=continuous)
    c = stream.counts
    before = None if continuous else p.system()
    startup = p.drain(read, buf, period, maximum)
    reported = 0
    align = time.monotonic()
    while True:
        n = read()
        now = time.monotonic()
        try:
            pause = stream.feed(buf, n, now)
        except RuntimeError as exc:
            if continuous:
                # Only an established session can retry. Activation failures
                # belong to the installer and its rollback transaction.
                failure = TimingError if isinstance(exc, TimingError) and stream.delivered >= 60 else RuntimeError
                raise failure(str(exc) + stream.timing_summary()) from exc
            raise
        if continuous:
            require(now - (c.last_start or align) < .45, "Camera stopped producing frames")
            if (report and stream.delivered >= reported + 15 and
                    stream.catch_up_by is None and stream.queued < 2):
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
    require(c.valid(age) and queued <= 1 and not stream.frame and not p.STOP,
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
            p.restore(device)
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


def unique_stock():
    stock = p.stock()
    processes, _ = camera_snapshot()
    verify_unique(stock, processes)


def rtc_processes():
    _, listeners = camera_snapshot()
    return listeners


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


def late_duplicate(tasks, managed, since, empty_snapshot=False):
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
    require((not empty_snapshot or started >= first_tick) and
            since - .1 <= started/hz <= since + 15 and
            started < tasks[stock] <= started + 3*hz and
            lower <= tasks[extra] < tasks[stock],
            "Cannot verify listener timing (ticks from rebind: camera %+d, "
            "extra %+d, managed %+d, prior empty check %s)" %
            (started-first_tick, tasks[extra]-first_tick, tasks[stock]-first_tick,
             "yes" if empty_snapshot else "no"))
    return {extra: tasks[extra]}


def reconcile(during, since=None, empty_snapshot=False, *, pacing_listener=None):
    """Keep the managed listener and retire only a proven duplicate."""
    current = rtc_processes()
    managed = p.stock()
    stock = int(managed[1].name)
    if set(current) == {stock}:
        return
    # Only a listener verified during capture AND seen just before rebind
    # can interrupt viewers on a timing fault. Never extend that permission
    # to a hotplug race, a saved recovery receipt or a replacement PID.
    reconnect = bool(during and pacing_listener)
    if reconnect:
        require(during == pacing_listener, "WebRTC changed since paced capture")
    if not during and since is not None:
        import service
        service.firmware()
        p.camera_compatibility()
        during = late_duplicate(current, managed, since, empty_snapshot)
    require(len(during) == 1 and set(current) == set(during) | {stock} and stock not in during,
            "Unexpected WebRTC ownership after rebind")
    pid, start = next(iter(during.items()))
    require(current[pid] == start < current[stock], "WebRTC identity changed")
    fd = os.pidfd_open(pid)
    try:
        guard(recovering=True, require_idle=False)
        check_listeners(current, retained=stock, allow_viewers=reconnect and not p.STOP)
        require((Path("/proc") / str(pid) / "cmdline").read_bytes().rstrip(b"\0")
                == os.fsencode(p.RTC), "Unexpected WebRTC arguments")
        require(rtc_processes() == current and p.stock() == managed,
                "WebRTC changed during recovery")
        check_listeners(current, retained=stock, allow_viewers=reconnect and not p.STOP)
        signal.pidfd_send_signal(fd, signal.SIGTERM)
        require(select.select([fd], [], [], 4)[0], "Extra WebRTC listener did not exit")
        print("Retired the verified duplicate WebRTC listener.")
    finally:
        os.close(fd)


@contextlib.contextmanager
def tracked_release(device):
    during = {}
    pacing_listener = None
    since = None
    verified = []
    # Keep a boot-local receipt only while the stock binding needs verification.
    with PENDING.open("x") as receipt:
        receipt.write(str(device))
    try:
        with protected_release(device) as verified:
            try:
                yield
            except TimingError as exc:
                pacing_listener = exc.pacing_listener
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
    finally:
        try:
            require(verified == [device], "Stock frame recovery unverified")
            reconcile(during, since, empty_snapshot=not during and since is not None,
                      pacing_listener=pacing_listener)
            unique_stock()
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


def preflight(*, boot=False, retry=False):
    require(not PENDING.exists(), "Restore stock camera operation before another trial")
    device, tasks, size, choices = p.check(require_idle=False) if retry else p.check()
    guard(require_idle=not retry)
    unique_stock()
    check_listeners([int(tasks[1].name)], allow_viewers=boot)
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
            check_listeners(tasks)
            print("Idle and viewer checks passed.")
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
    if args == ["restore"]:
        # Called under the manager's exclusive lock. Never bind an arbitrary
        # disconnected camera when there was no trial during this boot.
        p.check_model()
        guard()
        device = p.identify()
        if PENDING.exists():
            require(not PENDING.is_symlink(), "Unexpected recovery link")
            receipt = json.loads(PENDING.read_text())
            during = {}
            since = None
            empty_snapshot = isinstance(receipt, dict)
            if empty_snapshot:
                receipt, since = receipt["device"], receipt["rebind"]
                require(type(since) in (int, float) and since > 0, "Invalid recovery time")
            elif isinstance(receipt, list):
                receipt, pid, start = receipt
                require(type(pid) is int and pid > 1 and type(start) is int and start > 0,
                        "Invalid WebRTC recovery identity")
                during[pid] = start
            require(type(receipt) is int and receipt == device,
                    "Camera changed since the test. Check the camera manually.")
            # A v1 device-only receipt predates the rebind snapshot. Its
            # boot-local creation time bounds the original short failed start.
            p.restore(device)
            if during:
                reconcile(during)
            elif len(rtc_processes()) > 1:
                if since is None:
                    since = boot_time() - (time.time() - PENDING.stat().st_mtime)
                reconcile({}, since, empty_snapshot=empty_snapshot)
            verify_stock()
            PENDING.unlink()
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
