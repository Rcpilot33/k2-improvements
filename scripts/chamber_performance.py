"""Read-only K2 Plus stock chamber camera and system counters."""
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time

USB = Path("/sys/bus/usb/devices/3-1")
CONTROL = USB / "3-1:1.0"
STREAM = USB / "3-1:1.1"
UVC = Path("/sys/bus/usb/drivers/uvcvideo")
LINK = Path("/dev/v4l/by-id/main-video0")
CAM = "/usr/bin/cam_app"
RTC = "/usr/bin/webrtc_local"


def require(condition, why):
    if not condition:
        raise RuntimeError(why)


def check_model():
    require(os.geteuid() == 0, "Run as root")
    model = subprocess.check_output(["get_sn_mac.sh", "model"], timeout=4).strip()
    require(model == b"F008", "Only tested on K2 Plus (F008)")


def identify():
    fields = ("idVendor", "idProduct", "bcdDevice", "bConfigurationValue", "busnum")
    require([(USB / x).read_text().strip() for x in fields] ==
            ["1d6c", "0103", "0200", "1", "3"], "Different USB device")
    return int((USB / "devnum").read_text())


CAM_ARGS = ("-i", str(LINK), "-t", "0", "-w", "1920", "-h", "1080", "-f", "15", "-c")
CAM_PID = Path("/var/run/main-video0.pid")
RTC_PID = Path("/var/run/main-video0_webrtc_local.pid")


def stock_task(exe, pid):
    task = Path("/proc") / str(pid)
    require(pid > 1 and os.readlink(task / "exe") == exe, "Check stock PID for " + exe)
    if exe == CAM:
        args = (task / "cmdline").read_bytes().rstrip(b"\0").split(b"\0")[1:]
        require(args == list(map(os.fsencode, CAM_ARGS)), "Expected stock H264 1080p15 command")
        require(any(os.readlink(f) == "/dev/video0" for f in (task / "fd").iterdir()),
                "Stock camera has not opened video0")
    return task


def stock_hardware():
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


def stock():
    stock_hardware()
    return (stock_task(CAM, int(CAM_PID.read_text().strip())),
            stock_task(RTC, int(RTC_PID.read_text().strip())))


def uvc_counts(device):
    path = Path("/sys/kernel/debug/usb/uvcvideo/3-%d-1/stats" % device)
    vals = dict(re.findall(r"^(\w+):\s*(\d+)", path.read_text(), re.M))
    return int(vals["frames"]), int(vals["empty"])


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


def performance():
    check_model()
    device = identify()
    tasks = stock()
    print("Measuring stock chamber camera for five seconds...", flush=True)
    before = system()
    start = time.monotonic()
    first = uvc_counts(device)
    time.sleep(5)
    last = uvc_counts(device)
    elapsed = time.monotonic() - start
    after = system()
    require(stock() == tasks and identify() == device and last[0] > first[0] and last[1] >= first[1],
            "Stock counters stalled or reset")
    print("Stock %.2f fps, %.1f empty responses/s" %
          ((last[0]-first[0])/elapsed, (last[1]-first[1])/elapsed))
    resources(before, after)


if __name__ == "__main__":
    try:
        performance()
    except (OSError, RuntimeError, ValueError, KeyError, IndexError, StopIteration,
            ZeroDivisionError, subprocess.SubprocessError) as exc:
        sys.exit("Camera measurement unavailable (%s)" % exc)
