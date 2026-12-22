"""Install only the explicitly selected, continuous chamber camera extra."""
import hashlib
import io
import json
import time
import service
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import zipfile

HERE = Path(__file__).resolve().parent
TARGET = Path("/mnt/UDISK/bin/k2-chamber-pacing.pyz")
PENDING = Path("/var/run/k2-chamber-pacing.pending")
MARK = b"k2-improvements chamber pacing trial v1\n"
FILES = ("__main__.py", "chamber_usb.py", "service.py")


def bundle():
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as package:
        for name in FILES:
            data = (HERE / name).read_bytes().replace(b"\r\n", b"\n")
            compile(data, name, "exec")
            package.writestr(zipfile.ZipInfo(name), data)
        package.writestr(zipfile.ZipInfo("capture.so"), service.adapter())
    data = out.getvalue()
    return MARK + hashlib.sha256(data).hexdigest().encode() + b"\n" + data


def managed(path):
    if path.is_symlink() or not path.is_file():
        return False
    with path.open("rb") as f:
        if f.readline(100) != MARK:
            return False
        digest = f.readline(66)
        return digest == hashlib.sha256(f.read()).hexdigest().encode() + b"\n"


def install(path, data):
    if os.path.lexists(path) and not managed(path):
        raise RuntimeError("Unmanaged or modified file at %s" % path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as out:
        temp = Path(out.name)
        try:
            out.write(data)
            out.flush()
            os.fsync(out.fileno())
        except Exception:
            out.close()
            temp.unlink()
            raise
    try:
        if not managed(temp):
            raise RuntimeError("Verification failed")
        os.replace(temp, path)
    finally:
        if temp.exists():
            temp.unlink()


def remove(path):
    if not os.path.lexists(path):
        return
    if not managed(path):
        raise RuntimeError("Refusing to remove an unmanaged or modified file")
    path.unlink()


INIT = Path("/etc/init.d/k2-chamber-pacing")
BOOT = Path("/etc/rc.d/S99k2-chamber-pacing")
LINK = "../init.d/k2-chamber-pacing"
SCRIPT = HERE / "k2-chamber-pacing.init"


# Exact LF-normalized launcher shipped through 807be1d. Never replace edits.
LEGACY_INIT_SHA256 = "e4fca4035d51a675569c55ddec44be06edd688b3576ee08bad2b0db8aee0817f"
BOOT_COMMAND = ["/bin/sh", INIT.as_posix(), "wait-for-storage"]


def launcher():
    return SCRIPT.read_bytes().replace(b"\r\n", b"\n")


def owned_launcher():
    if INIT.is_symlink() or not INIT.is_file():
        return None
    data = INIT.read_bytes()
    if data == launcher() or hashlib.sha256(data).hexdigest() == LEGACY_INIT_SHA256:
        return data
    return None


def owns_init():
    return owned_launcher() is not None


def legacy_launcher():
    data = owned_launcher()
    return data is not None and data != launcher()


def enabled():
    return owns_init() and BOOT.is_symlink() and os.readlink(BOOT) == LINK


def check_paths():
    if os.path.lexists(TARGET) and not managed(TARGET):
        raise RuntimeError("Modified or unrelated camera package")
    if os.path.lexists(INIT) and not owns_init():
        raise RuntimeError("Existing or modified camera service")
    if os.path.lexists(BOOT) and not enabled():
        raise RuntimeError("Unexpected camera boot link")


def probe(action):
    return subprocess.call([sys.executable, "-B", str(HERE), action])


def state(path):
    if os.path.lexists(path) and not managed(path):
        return "File conflict"
    if legacy_launcher():
        return "Update available" if not PENDING.exists() or service.health() else "Recovery pending"
    if service.health():
        return "Continuous pacing" if enabled() else "Pacing (boot disabled)"
    if PENDING.exists():
        return "Starting or recovery pending"
    if not os.path.lexists(path):
        return "Stock"
    if path.read_bytes() != bundle():
        return "Update available"
    if enabled():
        return "Enabled, pacing inactive"
    return "Installed, continuous mode disabled"


def current():
    if not managed(TARGET) or TARGET.read_bytes() != bundle():
        return False
    check_paths()
    if INIT.exists() and owned_launcher() != launcher():
        return False
    if enabled():
        return bool(service.health())
    return not PENDING.exists() and not service.health()


def service_instance():
    """A registered procd instance can remain listed after its worker exits."""
    result = json.loads(subprocess.check_output(
        ["ubus", "call", "service", "list", '{"name":"k2-chamber-pacing"}'], timeout=5))
    if result == {}:
        return None
    instances = result[INIT.name]["instances"]
    if not instances:
        return None
    expected = ["/usr/bin/python3", "-B", TARGET.as_posix(), "run"]
    if (set(instances) != {"chamber"} or not isinstance(instances["chamber"], dict)
            or instances["chamber"].get("command") not in (
                expected, expected + ["boot"], BOOT_COMMAND)):
        raise RuntimeError("Unrecognized chamber service. No service stopped.")
    return instances["chamber"]


def report_instance(instance):
    if instance is None:
        print("Pacing service absent")
        return
    mode = "manual" if instance["command"][-1] == "run" else "boot"
    running = instance.get("running")
    if running is True:
        pid = instance.get("pid")
        print("Pacing service running (%s)" % mode, "PID %d" % pid if type(pid) is int else "")
    elif running is False:
        code = instance.get("exit_code")
        print("Pacing service stopped (%s)" % mode,
              "exit code %d" % code if type(code) is int else "exit code unavailable")
    else:
        print("Pacing service registered (%s), running state unknown" % mode)


def can_finish_recovery():
    # Only an opted-in installation whose worker is gone can recover as
    # part of an update. Never interrupt a boot or an active handoff.
    if not enabled():
        return False
    instance = service_instance()
    return instance is None or instance.get("running") is False


def waiting_for_storage(instance):
    # procd keeps the original command even after the shell execs Python.
    pid = instance.get("pid")
    if instance["command"] != BOOT_COMMAND or type(pid) is not int or pid <= 1:
        return False
    try:
        args = Path("/proc/%d/cmdline" % pid).read_bytes().rstrip(b"\0").split(b"\0")
    except OSError:
        return False
    return args == [os.fsencode(arg) for arg in BOOT_COMMAND]


def show_errors():
    if service.FAILURE.is_file():
        print("Last pacing attempt this boot")
        for line in service.FAILURE.read_text(encoding="ascii", errors="replace").splitlines()[:5]:
            print("  " + ascii(line)[1:-1][:700])


def diagnostics():
    print("Package", state(TARGET))
    print("Automatic startup", "enabled" if enabled() else "disabled")
    if service.health():
        print("Stock recovery armed while pacing is active")
    else:
        print("Recovery", "pending" if PENDING.exists() else "clear")
    if legacy_launcher():
        print("Older startup script. Use Update installer / apply updates to wait for UDISK at boot.")
    show_errors()
    try:
        instance = service_instance()
        report_instance(instance)
    except (ValueError, KeyError, TypeError, RuntimeError, OSError, subprocess.SubprocessError) as exc:
        print("Cannot verify pacing service", exc)
        return 1
    if instance and instance.get("running") is True and not service.health():
        try:
            waiting = service.SAVE_WAIT.read_text() == str(instance.get("pid"))
        except OSError:
            waiting = False
        if waiting:
            print("Stock camera rebound. Waiting for Klipper restart and motor readiness.")
            print("Automatic recovery in progress. Do not restart the service.")
            return 0
        if waiting_for_storage(instance):
            print("Waiting up to 60s for UDISK and the camera package.")
        else:
            print("Frame delivery not yet verified.")
        if instance["command"][-1] == "run":
            print("Check option 4 again after the camera starts.")
        else:
            print("Leave the printer idle. Boot may restart video. Check option 4 again.")
        return 0
    if probe("diagnose"):
        return 1
    if PENDING.exists() and not service.health():
        print("Leave the printer idle. Manual heating and open viewers are OK.")
        if enabled() and managed(TARGET):
            if TARGET.read_bytes() != bundle():
                print("Use Update installer / apply updates to finish recovery and keep pacing enabled.")
            print("Choose 1 to resume pacing. Camera viewers may reconnect.")
        print("Choose 3 to restore stock video and remove pacing.")
    elif not service.health():
        print("Choose 1 to enable pacing only when stock video is working.")


def control(command):
    if not owns_init():
        raise RuntimeError("Camera service changed")
    if command == "stop" and service_instance() is None:
        if service.health():
            raise RuntimeError("Pacing still active outside the managed service")
        print("Pacing service already stopped. Checking stock video.")
        return
    subprocess.run([str(INIT), command], check=True, timeout=60)


def stopped(*, resume=False):
    import fcntl
    # The worker and the independent rebind helper share this lock.
    with service.LOCK.open("a") as lock:
        until = time.monotonic() + 55
        while True:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= until:
                    raise RuntimeError("Wait for camera recovery and retry")
                time.sleep(.5)
        if resume:
            if probe("resume"):
                raise RuntimeError("Cannot verify chamber video before restarting pacing")
        elif PENDING.exists():
            if probe("restore"):
                raise RuntimeError("Stock recovery still pending")
        elif probe("verify-stock"):
            raise RuntimeError("Stock frames or process ownership not verified")
        service.HEALTH.unlink(missing_ok=True)


def create_init():
    data = launcher()
    previous = owned_launcher()
    if previous == data:
        return
    if previous is not None:
        replace_launcher(previous, data)
    else:
        with INIT.open("xb") as out:
            out.write(data)
            os.fchmod(out.fileno(), 0o755)
            out.flush()
            os.fsync(out.fileno())
    if owned_launcher() != data:
        raise RuntimeError("Camera launcher verification failed")


def replace_launcher(previous, data):
    with tempfile.NamedTemporaryFile(dir=INIT.parent, prefix=".k2-chamber-", delete=False) as out:
        temp = Path(out.name)
        try:
            out.write(data)
            os.fchmod(out.fileno(), 0o755)
            out.flush()
            os.fsync(out.fileno())
        except BaseException:
            out.close()
            temp.unlink()
            raise
    try:
        if owned_launcher() != previous:
            raise RuntimeError("Camera launcher changed during update")
        os.replace(temp, INIT)
    finally:
        if temp.exists():
            temp.unlink()


def start():
    control("start")
    until = time.monotonic() + 38
    while time.monotonic() < until:
        record = service.health()
        if record and record["frames"] >= 60:
            if not enabled():
                BOOT.symlink_to(LINK)
            if enabled() and current():
                return
            break
        time.sleep(.5)
    raise RuntimeError("Continuous frame delivery not verified")


def change(action):
    check_paths()
    existing = managed(TARGET)
    boot = enabled()
    if action == "remove":
        if not (existing or owns_init() or PENDING.exists()):
            print("No managed pacing installation or pending recovery.")
            return
        if probe("safe-stop"):
            raise RuntimeError("Check printer readiness and camera listeners before removal")
        if owns_init():
            control("stop")
        stopped()
        check_paths()
        if boot:
            BOOT.unlink()
        if owns_init():
            INIT.unlink()
        remove(TARGET)
        print("Stock operation verified. Continuous pacing removed.")
        return
    if action not in ("install", "update"):
        raise ValueError("Unknown camera action")
    if action == "update" and not existing:
        raise RuntimeError("Camera extra was not selected")
    if PENDING.exists() and not service.health():
        if not existing or not can_finish_recovery():
            raise RuntimeError("Recovery pending. Choose 3 to restore stock before installing.")
        if probe("eligible"):
            raise RuntimeError("Cannot finish stock recovery. Check camera diagnostics and retry the update.")
        stopped(resume=True)
        if PENDING.exists():
            raise RuntimeError("Stock recovery still pending")
    if probe("validate"):
        raise RuntimeError("Camera or idle checks failed")
    payload = bundle()
    if action == "update" and not boot:
        # An older diagnostic installation never opted into a boot service.
        install(TARGET, payload)
        if owns_init():
            create_init()
        if not current():
            raise RuntimeError("Camera package verification failed")
        print("Package updated. Continuous operation remains disabled.")
        return
    if boot and current():
        print("Continuous pacing is already active and current.")
        return
    previous = TARGET.read_bytes() if existing else None
    previous_init = owned_launcher()
    if previous_init is not None:
        control("stop")
        stopped(resume=True)
    try:
        install(TARGET, payload)
        create_init()
        start()
    except BaseException as exc:
        print("Activation failed.", exc, file=sys.stderr)
        show_errors()
        if owns_init():
            control("stop")
            stopped(resume=True)
        if not boot and enabled():
            BOOT.unlink()
        if previous_init is None and owns_init():
            INIT.unlink()
        elif previous_init is not None and previous_init != launcher() and owned_launcher() == launcher():
            replace_launcher(launcher(), previous_init)
        if previous is not None:
            install(TARGET, previous)
        else:
            remove(TARGET)
        raise
    print("Continuous pacing is active. Check the live picture in Fluidd.")


def main(action):
    if action == "state":
        print(state(TARGET))
        return 0
    if action == "details":
        try:
            cam = json.loads(Path("/tmp/.cam_version").read_text())["main_cam"]
        except (ValueError, OSError, TypeError, KeyError):
            cam = {}
        if service.health():
            cam = dict(manufactory="STD-9613V2", cur_version="20240727V003")
        for field, key in [("Camera", "manufactory"), ("Firmware", "cur_version")]:
            value = cam.get(key, "Unavailable") if isinstance(cam, dict) else "Unavailable"
            print("  %-12s %s" % (field, ascii(value)[:48].strip("'")))
        print("  %-12s %s" % ("Status", state(TARGET)))
        return 0
    if action == "current":
        return 0 if current() else 1
    if action == "eligible":
        if not managed(TARGET):
            return 1
        check_paths()
        if PENDING.exists() and not service.health() and not can_finish_recovery():
            return 1
        return probe("eligible")
    if action == "diagnostics":
        return diagnostics() or 0
    if action == "performance":
        return probe("live")
    import fcntl
    with open("/var/run/k2-chamber-install.lock", "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        change(action)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1] if len(sys.argv) == 2 else ""))
    except (OSError, RuntimeError, ValueError, TypeError, KeyError, subprocess.SubprocessError) as exc:
        sys.exit("Chamber camera installer stopped. %s" % exc)
