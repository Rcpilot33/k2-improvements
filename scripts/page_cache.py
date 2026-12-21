"""One guarded page-cache drop, shared by maintenance and protected restarts."""
import json
import os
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
INTERVAL = 1800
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
        if not managed and target != 0:
            raise RuntimeError("all heater targets must be zero")
    if managed:
        activity = status["k2_memory"]
        if (activity["monitor"] is not True or activity["stationary"] is not True
                or activity["batching"] is not True):
            raise RuntimeError("motion or commands pending, or monitor unavailable")
        for field in ("live_velocity", "live_extruder_velocity"):
            speed = status["motion_report"][field]
            if type(speed) not in (int, float) or speed != 0:
                raise RuntimeError("motion detected")
        seconds = activity["quiet_seconds"]
        if type(seconds) not in (int, float) or not seconds >= 10:
            raise Settling("waiting for ten quiet seconds")


class Settling(RuntimeError):
    pass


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
    lines = history()
    return float(lines[-1].split()[0]) if lines else 0.


def record(before, after, reason):
    line = "%.3f %s %s %d -> %d" % (time.monotonic(), time.strftime("%H:%M:%S"),
                                     reason, before, after)
    tmp = HISTORY.with_suffix(".new")
    tmp.write_text("\n".join(history()[-19:] + [line]) + "\n")
    tmp.replace(HISTORY)


def enabled():
    return (STATE / "selected").is_dir() and not (STATE / "disabled").exists()


def check_disk():
    values = {line.split(":")[0]: int(line.split()[1])
              for line in (PROC / "meminfo").read_text().splitlines()
              if line.startswith(("Dirty:", "Writeback:", "Buffers:"))}
    if values["Writeback"] or values["Dirty"] >= 4096 or values["Buffers"] < 65536:
        raise RuntimeError("waiting for writeback or buffer threshold")


def clear_once(managed=False, stop=None):
    if os.sysconf("SC_PAGE_SIZE") != 4096:
        raise RuntimeError("expected 4 KiB pages")
    if stop is not None:
        if not enabled() or stop.is_set() or time.monotonic() - last_clear() < INTERVAL:
            return
        check_disk()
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
    # Sync can take time. Never assume an earlier check or motor readiness
    # alone still means the printer is idle.
    require_idle(managed)
    if stop is not None and (stop.is_set() or not enabled()):
        return
    (PROC / "sys/vm/drop_caches").write_text("1\n")
    if page_drops() <= before:
        raise RuntimeError("page-cache clear could not be verified")
    after = snapshot("After ")
    if managed:
        record(capacity, after, "scheduled" if stop is not None else "manual/restart")
    print("Clean page cache cleared once.")
    return True


def locked_clear(managed, stop=None):
    import fcntl
    with open("/var/run/k2-page-cache.lock", "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return clear_once(managed, stop)


def monitor(stop, stationary):
    # One pending deadline. Manual and protected clears share the lock and
    # history. Never build a backlog of maintenance after a long print.
    due = time.monotonic() + INTERVAL
    while not stop.wait(10):
        try:
            if time.monotonic() < due or not stationary() or not enabled():
                continue
            due = max(due, last_clear() + INTERVAL)
            if time.monotonic() >= due and locked_clear(True, stop):
                due = time.monotonic() + INTERVAL
        except (OSError, RuntimeError, KeyError, TypeError, ValueError):
            # Busy, writeback or unverifiable state. Retry without log spam.
            continue


def diagnostics():
    snapshot("Current")
    for line in (PROC / "buddyinfo").read_text().splitlines():
        if line.split()[3:4] == ["Normal"]:
            print("Free blocks:", " ".join("%dKiB=%s" % (4 << i, n)
                                          for i, n in enumerate(line.split()[4:])))
    for line in (PROC / "meminfo").read_text().splitlines():
        if line.startswith(("MemFree:", "MemAvailable:", "Buffers:", "Cached:", "Dirty:", "Writeback:")):
            print(line)


def main():
    model = subprocess.check_output(["get_sn_mac.sh", "model"], timeout=3).strip()
    if model not in (b"F008", b"F012"):
        raise RuntimeError("unsupported printer model")
    locked_clear(model == b"F008" and (STATE / "selected").is_dir())


if __name__ == "__main__":
    try:
        if sys.argv[1:] == ["--clear-once"]:
            main()
        elif sys.argv[1:] == ["--stats"]:
            diagnostics()
        elif sys.argv[1:] == ["--history"]:
            print("Uptime (s), time, source, 16 KiB capacity before -> after")
            print("\n".join(history()) or "No verified clears this boot.")
        elif sys.argv[1:] == ["--verify"]:
            with urlopen(QUERY + EXTRA, timeout=3) as response:
                state = json.load(response)["result"]["status"]["k2_memory"]
            if state["monitor"] is not True or state["batching"] is not True:
                raise RuntimeError("memory management did not start")
        else:
            sys.exit("Unknown page cache operation")
    except (OSError, RuntimeError, subprocess.SubprocessError, KeyError, TypeError, ValueError) as exc:
        sys.exit("Page-cache maintenance incomplete (%s)" % exc)
