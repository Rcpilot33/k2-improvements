"""Install only the explicitly selected, continuous chamber camera extra."""
import hashlib
import io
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


def owns_init():
    return (not INIT.is_symlink() and INIT.is_file() and
            INIT.read_bytes() == SCRIPT.read_bytes().replace(b"\r\n", b"\n"))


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
    if enabled():
        return bool(service.health())
    return not PENDING.exists() and not service.health()


def control(command):
    if not owns_init():
        raise RuntimeError("Camera service changed")
    subprocess.run([str(INIT), command], check=True, timeout=60)


def stopped():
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
        if PENDING.exists() and probe("restore"):
            raise RuntimeError("Stock recovery still pending")
        if probe("verify-stock"):
            raise RuntimeError("Stock frames or process ownership not verified")
        service.HEALTH.unlink(missing_ok=True)


def create_init():
    if not owns_init():
        with INIT.open("xb") as out:
            out.write(SCRIPT.read_bytes().replace(b"\r\n", b"\n"))
            os.fchmod(out.fileno(), 0o755)
            out.flush()
            os.fsync(out.fileno())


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
        if owns_init():
            if probe("safe-stop"):
                raise RuntimeError("Close viewers and leave the printer idle")
            control("stop")
        if existing or owns_init() or PENDING.exists():
            stopped()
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
    if probe("validate"):
        raise RuntimeError("Camera or idle checks failed")
    payload = bundle()
    if action == "update" and not boot:
        # An older diagnostic installation never opted into a boot service.
        install(TARGET, payload)
        if not current():
            raise RuntimeError("Camera package verification failed")
        print("Package updated. Continuous operation remains disabled.")
        return
    if boot and current():
        print("Continuous pacing is already active and current.")
        return
    previous = TARGET.read_bytes() if existing else None
    had_init = owns_init()
    if had_init:
        control("stop")
        stopped()
    try:
        install(TARGET, payload)
        create_init()
        start()
    except BaseException:
        if owns_init():
            control("stop")
            stopped()
        if not boot and enabled():
            BOOT.unlink()
        if not had_init and owns_init():
            INIT.unlink()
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
        import json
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
        if not managed(TARGET) or (PENDING.exists() and not service.health()):
            return 1
        check_paths()
        return probe("eligible")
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
    except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as exc:
        sys.exit("Chamber camera installer stopped. %s" % exc)
