"""Guard the two reporting requests on the verified K2 Plus 1.1.8.0 build."""
import hashlib
import os
from pathlib import Path
import subprocess
import sys
import tempfile


BIN = Path("/usr/bin")
FACTORY = Path("/rom/usr/bin/ai_capture")
IMAGES = Path("/mnt/UDISK/ai_image")
CAPTURE = "96b0e8f2baca82442ec5ba207c9e4ccb1052fb677a7d37e45b37e29b92134bfd"
SERVERS = {
    "master-server": "b54803954b106ccf8aa0ced0b6fbee8b995bd7d0da07b64f4a145d9569f3c36e",
    "display-server": "0e23e687276a989c286d25d9cf137a1c08ca1643f294a77afbda4e6d8ba25190",
}
REQUESTS = ("key610_capture.bmp", "error_capture.bmp")
GUARD = b"""#!/bin/sh
# k2-improvements reporting photos v1
case "$1:$2" in
    0:key610_capture.bmp|0:error_capture.bmp)
        echo 'Reporting photo blocked'
        exit 1
        ;;
esac
exec /rom/usr/bin/ai_capture "$@"
"""


def digest(path):
    if path.is_symlink() or not path.is_file() or not os.access(str(path), os.X_OK):
        raise RuntimeError("Expected an executable file at %s" % path)
    h = hashlib.sha256()
    with path.open("rb") as src:
        for chunk in iter(lambda: src.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def installed():
    if digest(FACTORY) != CAPTURE:
        raise RuntimeError("Unrecognized factory ai_capture")
    for name, expected in SERVERS.items():
        if digest(BIN / name) != expected:
            raise RuntimeError("Unrecognized firmware component %s" % name)
    active = digest(BIN / "ai_capture")
    if active == CAPTURE:
        return False
    if active != hashlib.sha256(GUARD).hexdigest():
        raise RuntimeError("Custom or damaged ai_capture. Leaving it in place.")
    return True


def replace(data):
    target = BIN / "ai_capture"
    out = tempfile.NamedTemporaryFile(dir=str(BIN), prefix=".reporting-photos-", delete=False)
    tmp = Path(out.name)
    try:
        with out:
            out.write(data)
            out.flush()
            os.fsync(out.fileno())
        tmp.chmod(0o755)
        if tmp.read_bytes() != data:
            raise RuntimeError("Staging failed")
        os.replace(str(tmp), str(target))
    finally:
        if tmp.exists():
            tmp.unlink()


def manage(action):
    enabled = installed()
    if action == "state":
        print("BLOCKED" if enabled else "FACTORY")
        return True
    if action == "check":
        return enabled
    if action == "update" and not enabled:
        return False
    if action not in ("install", "update", "remove"):
        raise ValueError("Unknown action")
    if subprocess.call(["pidof", "ai_capture"], stdout=subprocess.DEVNULL) != 1:
        raise RuntimeError("Could not confirm the capture helper is idle")
    if action != "remove":
        # A stale input could still be converted if the caller ignores failure.
        for name in REQUESTS:
            if os.path.lexists(str(IMAGES / name)):
                raise RuntimeError("Existing reporting input %s. Retry when idle." % name)
    wanted = action != "remove"
    if enabled != wanted:
        replace(GUARD if wanted else FACTORY.read_bytes())
    if installed() != wanted:
        raise RuntimeError("Capture helper verification failed")
    return True


if __name__ == "__main__":
    try:
        sys.exit(0 if manage(sys.argv[1]) else 1)
    except (OSError, RuntimeError, ValueError) as error:
        print(error, file=sys.stderr)
        sys.exit(1)
