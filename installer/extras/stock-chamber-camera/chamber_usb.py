"""USB controls and bulk payload pacing for the stock STD-9613V2 camera."""
from array import array
from collections import deque
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import struct
import time
from urllib.request import urlopen

USB = Path("/sys/bus/usb/devices/3-1")
CONTROL = USB / "3-1:1.0"
STREAM = USB / "3-1:1.1"
UVC = Path("/sys/bus/usb/drivers/uvcvideo")
LINK = Path("/dev/v4l/by-id/main-video0")
CAM = "/usr/bin/cam_app"
RTC = "/usr/bin/webrtc_local"
BIND_ID = "3-1:1.0"
STOP = False


def require(condition, why):
    if not condition:
        raise RuntimeError(why)


def cancel(*args):
    global STOP
    STOP = True


def idle():
    url = ("http://127.0.0.1:7125/printer/objects/query?"
           "webhooks=state&print_stats=state&idle_timeout=state"
           "&virtual_sdcard=is_active&pause_resume=is_paused&extruder=target"
           "&heater_bed=target&heater_generic%20chamber_heater=target&motor_control=motor_ready")
    with urlopen(url, timeout=2) as r:
        s = json.load(r)["result"]["status"]
    require(s["webhooks"]["state"] == "ready" and
            s["print_stats"]["state"] in ("standby", "complete", "cancelled") and
            s["idle_timeout"]["state"].lower() in ("idle", "ready") and
            s["motor_control"]["motor_ready"] and not s["pause_resume"]["is_paused"] and
            not s["virtual_sdcard"]["is_active"] and
            all(s[key]["target"] == 0 for key in
                ("extruder", "heater_bed", "heater_generic chamber_heater")),
            "Printer must be ready and idle")


def check_model():
    require(os.geteuid() == 0, "Run as root")
    model = subprocess.check_output(["get_sn_mac.sh", "model"], timeout=4).strip()
    require(model == b"F008", "Only tested on K2 Plus (F008)")


def identify():
    fields = ("idVendor", "idProduct", "bcdDevice", "bConfigurationValue", "busnum")
    require([(USB / x).read_text().strip() for x in fields] ==
            ["1d6c", "0103", "0200", "1", "3"], "Different USB device")
    return int((USB / "devnum").read_text())


def parse_descriptors(data):
    """Require a single known H264 frame size on the bulk streaming interface."""
    i = 0
    interface = fmt = version = None
    choices = set()
    bulk = False
    while i < len(data):
        length = data[i]
        require(2 <= length <= len(data) - i, "Invalid USB descriptor")
        d = data[i:i+length]
        i += length
        if d[1] == 4:
            interface, fmt = (d[2], d[3], d[5], d[6]), None
        elif interface == (0, 0, 14, 1) and d[1:3] == b"\x24\x01":
            version = int.from_bytes(d[3:5], "little")
        elif interface == (1, 0, 14, 2):
            if d[1] == 5 and d[2] == 0x83 and d[3] & 3 == 2 and d[4:6] == b"\0\2":
                bulk = True
            if d[1] != 0x24:
                continue
            if d[2] in (4, 6, 16, 19):
                fmt = d[3] if d[2] in (4, 16) and d[5:9] == b"H264" else None
            if fmt and d[2] in (5, 17) and struct.unpack_from("<HH", d, 5) == (1920, 1080):
                choices.add((fmt, d[3]))
    require(bulk and choices and version in (0x100, 0x110, 0x150),
            "Cannot verify H264 1080p bulk EP83 or UVC version (version %s, formats %s, bulk %s)"
            % (version, choices, bulk))
    return (26 if version < 0x110 else 34 if version < 0x150 else 48), choices


def stock_pid(exe, suffix):
    pid = int(Path("/var/run/main-video0%s.pid" % suffix).read_text().strip())
    task = Path("/proc") / str(pid)
    require(pid > 1 and os.readlink(task / "exe") == exe, "Check stock PID for " + exe)
    if exe == CAM:
        args = (task / "cmdline").read_bytes().rstrip(b"\0").split(b"\0")[1:]
        require(args == [b"-i", bytes(LINK), b"-t", b"0", b"-w", b"1920", b"-h",
                         b"1080", b"-f", b"15", b"-c"], "Expected stock H264 1080p15 command")
        require(any(os.readlink(f) == "/dev/video0" for f in (task / "fd").iterdir()),
                "Stock camera has not opened video0")
    return task


def stock():
    require(LINK.resolve(strict=True) == Path("/dev/video0") and
            USB.resolve() in Path("/sys/class/video4linux/video0").resolve(strict=True).parents,
            "Stock link or camera path mismatch")
    for intf in (CONTROL, STREAM):
        require((intf / "driver").resolve(strict=True) == UVC.resolve(strict=True),
                "Unexpected camera driver")
    cam = json.loads(Path("/tmp/.cam_version").read_text())["main_cam"]
    require(cam["manufactory"] == "STD-9613V2" and cam["cur_version"] == "20240727V003"
            and cam.get("can_update") is False and not cam.get("newest_fw_path"),
            "Unexpected camera firmware or pending update")
    return stock_pid(CAM, ""), stock_pid(RTC, "_webrtc_local")


def uvc_counts(device):
    path = Path("/sys/kernel/debug/usb/uvcvideo/3-%d-1/stats" % device)
    vals = dict(re.findall(r"^(\w+):\s*(\d+)", path.read_text(), re.M))
    return int(vals["frames"]), int(vals["empty"])


def camera_compatibility():
    identify()
    for path, digest in (
        ("/etc/hotplug.d/usb/60-v4l", "9ab5b52e1de0d8938b9385ea71bb6ea21cfc976b761b906520369dbe275f7841"),
        ("/usr/bin/auto_uvc.sh", "e6e438efc2e55c6c56a516a0922c3002ec7d11d4668ec93d30f404d650118308"),
    ):
        require(hashlib.sha256(Path(path).read_bytes()).hexdigest() == digest,
                "Different hotplug script, review before testing " + path)
    return parse_descriptors((USB / "descriptors").read_bytes())


def check(require_idle=True):
    check_model()
    device = identify()
    if require_idle:
        idle()
    pids = stock()
    size, choices = camera_compatibility()
    require(Path("/tmp/.video_3-1:1.0").read_text().strip() == str(LINK),
            "Stock hotplug tracking missing")
    require(all(os.access(UVC / f, os.W_OK) for f in ("bind", "unbind"))
            and os.access("/dev/bus/usb/003/%03d" % device, os.R_OK | os.W_OK),
            "Cannot verify USB access")
    print("Stock STD-9613V2  EP83  UVC control bytes", size, "1080p H264 indexes", sorted(choices))
    uvc_counts(device)
    return device, pids, size, choices


def usb_control(fd, block, selector, read):
    """Standard UVC VS_PROBE / VS_COMMIT only. No extension or firmware commands."""
    import fcntl
    p = bytearray(struct.pack("@BBHHHIP", 0xa1 if read else 0x21, 0x81 if read else 1,
                              selector << 8, 1, len(block), 700, block.buffer_info()[0]))
    n = fcntl.ioctl(fd, 0xc0005500 | len(p) << 16, p, True)
    require(n == len(block), "Short UVC control response")


def negotiate(fd, size, choices):
    import fcntl
    fcntl.ioctl(fd, 0x8004550f, struct.pack("I", 1))  # claim streaming interface
    b = array("B", bytes(size))
    usb_control(fd, b, 1, True)
    for _ in range(2):
        interval = struct.unpack_from("<I", b, 4)[0]
        require((b[2], b[3]) in choices and 665000 <= interval <= 668000,
                "Current probe is not stock 1080p15 (format %d frame %d interval %d)" %
                (b[2], b[3], interval))
        if _ == 0:
            usb_control(fd, b, 1, False)
            usb_control(fd, b, 1, True)
    payload = struct.unpack_from("<I", b, 22)[0]
    require(payload == 5120, "Unexpected maximum payload %d" % payload)
    print("Negotiated stock interval %.3f ms, max payload %d" % (interval / 10000, payload))
    usb_control(fd, b, 2, False)
    return interval / 1e7, payload


class Cadence:
    """Predict the next continuous read without accumulating host delays."""

    def __init__(self, period):
        # Aim about 65 us early per frame at 15 fps. A bare header between
        # frames tells us when to move forward again, even on a slow clock.
        self.interval = period * (1 - 1/1024)
        self.empty_at = None
        self.behind = 0
        self.empty_adjustments = self.lag_adjustments = 0
        self.offset = self.max_lag = 0.

    def advance(self, due, start, draining=False):
        if due is None:
            due = start + .0008
        self.offset = start - due
        self.max_lag = max(self.max_lag, self.offset)
        # After a queue drain we can probe before the predicted deadline.
        # Advance the schedule only if the next frame is actually available.
        if not draining:
            due = min(due, start + .0008)
        if self.empty_at is not None:
            # A header-only read can itself finish late. Bound its influence
            # and use only the last one, never the number of retries.
            adjustment = min(.002, max(0., self.empty_at + .001 - due))
            if adjustment:
                due += adjustment
                self.empty_adjustments += 1
            self.empty_at = None
        # Move forward by 1 ms only after eight consecutive late starts.
        # An isolated scheduler stall must not shift the next eight reads.
        self.behind = self.behind + 1 if start - due > .004 else 0
        if self.behind == 8:
            due += .001
            self.behind = 0
            self.lag_adjustments += 1
        return due + self.interval


class Payloads:
    """Count once per UVC payload, even when it spans multiple bulk reads."""
    def __init__(self, maximum, period, paced, continuous=False):
        self.maximum, self.period, self.paced = maximum, period, paced
        self.cadence = Cadence(period) if continuous else None
        self.frames = self.empty = self.data = self.errors = self.invalid = 0
        self.missing = self.zero = self.reads = self.length = 0
        self.last_start = self.start = self.fid = None
        self.max_gap = self.max_size = self.size = 0
        self.header = self.flags = 0
        self.deadline = None
        self.check_queue = False
        self.extra_frames = 0
        self.checks = 0
        self.pts = deque(maxlen=2)
        self.fids = deque(maxlen=2)
        self.times = deque(maxlen=2)
        self.frame_pts = None

    def feed(self, buf, n, now):
        self.reads += 1
        if not n:
            self.zero += 1
            if not self.length:
                return .001 if self.paced else 0
        if not self.length:
            if n < 2 or not 2 <= buf[0] <= n:
                self.invalid += 1
                return 0
            self.header, self.flags = buf[0], buf[1]
            self.timestamp = (struct.unpack_from("<I", buf, 2)[0]
                              if self.flags & 4 and self.header >= 6 else None)
            if self.flags & 64:
                self.errors += 1
            if self.start is not None and self.fid != self.flags & 1:
                self.missing += 1
                self.start, self.size = None, 0
        self.length += n
        if n == len(buf) and self.length < self.maximum:
            return 0
        size = self.length - self.header
        self.length = 0
        if size:
            if self.start is None:
                self.start, self.fid = now, self.flags & 1
                self.frame_pts = self.timestamp
            self.size += size
            self.data += size
        else:
            self.empty += 1
        if self.flags & 2 and self.start is not None:
            return self.finish(now)
        if self.paced and not size:
            if self.cadence and self.start is None:
                self.cadence.empty_at = now
            if self.check_queue and self.start is None:
                self.check_queue = False
                return max(0, self.deadline - now)
            return .001 if self.start is None else .00025
        return 0

    def finish(self, now):
        self.frames += 1
        self.pts.append(self.frame_pts)
        self.fids.append(self.fid)
        self.times.append(self.start)
        self.max_size = max(self.max_size, self.size)
        if self.last_start is not None:
            self.max_gap = max(self.max_gap, self.start - self.last_start)
        self.last_start = self.start
        self.start, self.size = None, 0
        if self.paced:
            # Count every complete frame once, including frames drained
            # immediately. The first idle header resumes the updated deadline.
            if self.cadence:
                self.deadline = self.cadence.advance(self.deadline, self.last_start, self.check_queue)
            if self.check_queue:
                self.extra_frames += 1
                return 0
            if not self.cadence:
                # Preserve the original schedule for the bounded diagnostic trial.
                if self.deadline is None or self.last_start > self.deadline + .004:
                    self.deadline = self.last_start + .0008
                self.deadline += self.period
            # Every eight frames, look once for a pending frame. Drain
            # contiguous data until the camera first returns a bare header.
            # These checks count toward the reported empty traffic.
            if self.frames % 8 == 0:
                self.check_queue = True
                self.checks += 1
                return 0
            return max(0, self.deadline - now)
        return 0

    def valid(self, duration):
        return (self.frames >= .95 * duration / self.period and
                self.frames <= 1.05 * duration / self.period and
                self.max_gap < self.period * 1.7 and self.data > 0 and
                not (self.invalid or self.errors or self.missing))


def system():
    cpu = list(map(int, Path("/proc/stat").read_text().splitlines()[0].split()[1:9]))
    irq = next(sum(map(int, x.split()[1:3])) for x in Path("/proc/interrupts").read_text().splitlines()
               if "ehci_hcd:usb3" in x)
    avail = next(int(x.split()[1]) for x in Path("/proc/meminfo").read_text().splitlines()
                 if x.startswith("MemAvailable:"))
    ticks = {}
    for proc in Path("/proc").iterdir():
        if not proc.name.isdigit():
            continue
        f = proc / "stat"
        try:
            text = f.read_text()
            if "python" not in text:
                continue
            cmd = (f.parent / "cmdline").read_bytes().split(b"\0")
            if len(cmd) < 2 or os.path.basename(cmd[1]) not in (b"klippy.py", b"moonraker.py"):
                continue
            t = text.rsplit(")", 1)[1].split()
            ticks[os.path.basename(cmd[1])] = (f.parent.name, int(t[11]) + int(t[12]))
        except OSError:
            pass
    return time.monotonic(), cpu, irq, int((USB / "urbnum").read_text()), avail/1024, ticks


def resources(a, b):
    elapsed = b[0] - a[0]
    delta = [y-x for x, y in zip(a[1], b[1])]
    total = sum(delta)
    busy = 100 * (total-delta[3]-delta[4])/total
    def service(name):
        if name in a[5] and name in b[5] and a[5][name][0] == b[5][name][0]:
            return "%.2f%%" % (100*(b[5][name][1]-a[5][name][1])/total)
        return "unknown"
    print("Busy %.2f%%  IRQ/s %.1f  requests/s %.1f  available %.1f MiB  Klipper %s  Moonraker %s"
          % (busy, (b[2]-a[2])/elapsed, (b[3]-a[3])/elapsed, b[4],
             service(b"klippy.py"), service(b"moonraker.py")), flush=True)


def drain(read, buf, period, maximum):
    # Find an idle boundary after the telemetry/stock handover. Treat any
    # partial frame as unfinished, even on a header-only return.
    pending = Payloads(maximum, period, False)
    end = time.monotonic() + .25
    while time.monotonic() < end and pending.frames < 10:
        n = read()
        empty = pending.empty
        pending.feed(buf, n, time.monotonic())
        if pending.empty > empty and pending.start is None:
            return pending.frames
    raise RuntimeError("Camera queue did not reach an idle boundary")


def wait_removed(pids):
    for _ in range(100):
        if not any(p.exists() for p in pids) and not os.path.lexists(LINK) and not (
                STREAM / "driver").exists():
            return
        time.sleep(.1)
    raise RuntimeError("Stock hotplug handler did not finish removing the camera")


def restore(device):
    require(identify() == device, "USB device changed, check the printer before continuing")
    if not (CONTROL / "driver").exists():
        (UVC / "bind").write_text(BIND_ID)
    for _ in range(45):
        try:
            stock()
            first = uvc_counts(device)
            time.sleep(.8)
            if uvc_counts(device)[0] > first[0]:
                print("Stock camera restored, frame counter advancing.", flush=True)
                return
        except (OSError, ValueError, RuntimeError, KeyError):
            pass
        time.sleep(.3)
    raise RuntimeError("Stock camera not verified. Do not print until the camera has recovered.")
