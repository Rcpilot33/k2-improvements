"""Guarded K2 page-cache maintenance and firmware restart clears."""
from http.client import HTTPException
import json
import os
import re
from pathlib import Path
import subprocess
import sys
import time
from urllib.request import urlopen


PROC = Path("/proc")
QUERY = ("http://127.0.0.1:7125/printer/objects/query?webhooks=state"
         "&motor_control=motor_ready&print_stats=state&idle_timeout=state"
         "&virtual_sdcard=is_active&pause_resume=is_paused&extruder=target"
         "&heater_bed=target&heater_generic%20chamber_heater=target")
HEATERS = ("extruder", "heater_bed", "heater_generic chamber_heater")
STATE = Path("/mnt/UDISK/root/.k2-improvements/installer-state/updater/memory-management")
HISTORY = Path("/var/run/k2-memory-history")
UPGRADE_LOG = Path("/mnt/UDISK/creality/userdata/log/upgrade-server.log")
MAINTENANCE_REVISION = 8
RESTART_WINDOW = 60
EXTRA = "&k2_memory&motion_report=live_velocity,live_extruder_velocity"


def require_idle(managed=False):
    with urlopen(QUERY + (EXTRA if managed else ""), timeout=2) as response:
        data = json.load(response)
    if "error" in data:
        raise RuntimeError("Moonraker could not verify printer activity")
    status = data["result"]["status"]
    if not (status["webhooks"]["state"] == "ready"
            and status["motor_control"]["motor_ready"] is True
            and status["print_stats"]["state"] in ("standby", "complete", "cancelled")
            and status["idle_timeout"]["state"] in ("Idle", "Ready")
            and status["virtual_sdcard"]["is_active"] is False
            and status["pause_resume"]["is_paused"] is False):
        raise RuntimeError("printer must be ready and idle with no active or paused job")
    for heater in HEATERS:
        target = status[heater]["target"]
        if type(target) not in (float, int) or not 0 <= target < float("inf"):
            raise RuntimeError("heater status unavailable")
        if target != 0:
            raise RuntimeError("all heater targets must be zero")
    if managed:
        activity = status["k2_memory"]
        if activity["restart_only"] is not True or activity["stationary"] is not True:
            raise RuntimeError("motion or commands pending, or restart hook unavailable")
        for field in ("live_velocity", "live_extruder_velocity"):
            speed = status["motion_report"][field]
            if type(speed) not in (int, float) or speed != 0:
                raise RuntimeError("motion detected")
        seconds = activity["quiet_seconds"]
        if type(seconds) not in (int, float) or not 10 <= seconds < float("inf"):
            raise Settling("waiting for ten quiet seconds")


class Settling(RuntimeError):
    pass


class UnverifiedClear(RuntimeError):
    """A drop may already have happened. Do not retry on the next poll."""


def page_drops():
    for line in (PROC / "vmstat").read_text().splitlines():
        if line.startswith("drop_pagecache "):
            return int(line.split()[1])
    raise RuntimeError("kernel page-cache drop counter unavailable")


def snapshot(label):
    # RC1 has 4 KiB pages. Capacity includes potential splits of larger
    # blocks in the Normal zone, before allocator restrictions.
    for line in (PROC / "buddyinfo").read_text().splitlines():
        fields = line.split()
        if fields[3:4] == ["Normal"] and len(fields) >= 7:
            blocks = [int(value) for value in fields[6:]]
            capacity = sum(n << order for order, n in enumerate(blocks))
            print("%s  Normal zone 16 KiB blocks %d, capacity %d" %
                  (label, blocks[0], capacity), flush=True)
            return capacity
    raise RuntimeError("Normal zone memory counters unavailable")


def history():
    if not HISTORY.exists():
        return []
    return HISTORY.read_text().splitlines()[-20:]


def last_clear():
    rows = history()
    return float(rows[-1].split()[0]) if rows else 0.


def record(before, after, reason):
    line = "%.3f %s %s %d -> %d" % (time.monotonic(), time.strftime("%H:%M:%S"),
                                     reason, before, after)
    tmp = HISTORY.with_suffix(".new")
    tmp.write_text("\n".join(history()[-19:] + [line]) + "\n")
    tmp.replace(HISTORY)


def restart_enabled():
    return ((STATE / "selected").is_dir()
            and (STATE.parent / "clear-page-cache-after-restart").is_dir())


def clear_once(managed=False, stop=None, *, restart_at=None, protected=False):
    if os.sysconf("SC_PAGE_SIZE") != 4096:
        raise RuntimeError("expected 4 KiB pages")

    def permitted():
        if protected:
            return (STATE.parent / "clear-page-cache-after-restart").is_dir()
        if restart_at is None:
            return True
        return (managed and stop is not None and not stop.is_set() and restart_enabled()
                and last_clear() < restart_at and time.monotonic() - restart_at <= RESTART_WINDOW)

    if not permitted():
        return
    reason = "firmware-restart" if restart_at is not None else "protected" if protected else "manual"
    try:
        require_idle(managed)
    except Settling:
        if stop is not None:
            raise
        time.sleep(10)
        require_idle(managed)
    capacity = snapshot("Before")
    before = page_drops()
    os.sync()
    # A job or heater may have started during sync.
    require_idle(managed)
    if not permitted():
        return
    try:
        (PROC / "sys/vm/drop_caches").write_text("1\n")
        if page_drops() <= before:
            raise RuntimeError("kernel counter did not advance")
        after = snapshot("After ")
        record(capacity, after, reason)
        print("Clean page cache cleared once.")
    except (OSError, RuntimeError, ValueError, IndexError) as exc:
        raise UnverifiedClear("page-cache clear could not be verified or recorded (%s)" % exc) from exc
    return True


def locked_clear(managed, stop=None, *, restart_at=None, protected=False):
    import fcntl
    with open("/var/run/k2-page-cache.lock", "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return clear_once(managed, stop, restart_at=restart_at, protected=protected)


def restart_supported():
    # The installed hook can survive an OTA. Only enable it on a known
    # running firmware, never from a downloaded update filename.
    if subprocess.check_output(["get_sn_mac.sh", "model"], timeout=3).strip() != b"F008":
        return False
    version = None
    with UPGRADE_LOG.open("rb") as log:
        for line in log:
            for match in re.finditer(rb"sys = ([0-9]+(?:\.[0-9]+){3}[\w.+-]*)", line):
                version = match.group(1)
    return version == b"1.1.8.0"


def monitor(stop):
    # Retry readiness only during the first minute. Never retry a drop.
    started = time.monotonic()
    if not restart_supported():
        return
    while restart_enabled() and not stop.wait(10):
        if time.monotonic() - started > RESTART_WINDOW:
            return
        try:
            return locked_clear(True, stop, restart_at=started)
        except UnverifiedClear:
            raise
        except (OSError, RuntimeError, KeyError, TypeError, ValueError, IndexError,
                HTTPException, OverflowError):
            continue


def allocation_stalls():
    # Kernels report either a single count or one per allocation zone.
    # Never add the aggregate to the zone counts or report missing data as 0.
    counts = {}
    try:
        for line in (PROC / "vmstat").read_text().splitlines():
            if not line.startswith("allocstall"):
                continue
            name, value = line.split()
            if name == "allocstall" or name.startswith("allocstall_"):
                if name in counts or not value.isdecimal():
                    return "unavailable"
                counts[name] = int(value)
    except (OSError, ValueError):
        return "unavailable"
    if "allocstall" in counts:
        return str(counts["allocstall"])
    if not counts:
        return "unavailable"
    zones = " ".join("%s=%d" % (name.split("_", 1)[1], value)
                     for name, value in counts.items())
    return "%d (%s)" % (sum(counts.values()), zones)


def diagnostics():
    snapshot("Current")
    for line in (PROC / "buddyinfo").read_text().splitlines():
        if line.split()[3:4] == ["Normal"]:
            print("Free blocks:", " ".join("%dKiB=%s" % (4 << i, n)
                                          for i, n in enumerate(line.split()[4:])))
    for line in (PROC / "meminfo").read_text().splitlines():
        if line.startswith(("MemFree:", "MemAvailable:", "Buffers:", "Cached:", "Dirty:", "Writeback:")):
            print(line)
    print("Allocation stalls since boot:", allocation_stalls())


def verify():
    with urlopen(QUERY + EXTRA, timeout=3) as response:
        state = json.load(response)["result"]["status"]["k2_memory"]
    if (state.get("restart_only") is not True
            or state.get("maintenance_revision") != MAINTENANCE_REVISION):
        raise RuntimeError("restart-only cache hook is missing or outdated")


def main(protected=False):
    model = subprocess.check_output(["get_sn_mac.sh", "model"], timeout=3).strip()
    if model not in (b"F008", b"F012"):
        raise RuntimeError("unsupported printer model")
    managed = model == b"F008" and (STATE / "selected").is_dir() and restart_supported()
    locked_clear(managed, protected=protected)


if __name__ == "__main__":
    try:
        if sys.argv[1:] == ["--clear-once"]:
            main()
        elif sys.argv[1:] == ["--protected-restart"]:
            main(protected=True)
        elif sys.argv[1:] == ["--stats"]:
            diagnostics()
        elif sys.argv[1:] == ["--history"]:
            print("Uptime (s), time, source, 16 KiB capacity before -> after")
            print("\n".join(history()) or "No verified clears this boot.")
        elif sys.argv[1:] == ["--verify"]:
            verify()
        else:
            sys.exit("Unknown page cache operation")
    except (OSError, RuntimeError, subprocess.SubprocessError, KeyError, TypeError, ValueError) as exc:
        sys.exit("Page-cache maintenance incomplete (%s)" % exc)
