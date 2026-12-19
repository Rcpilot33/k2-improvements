"""One guarded page-cache drop, shared by maintenance and protected restarts."""
import json
import os
from pathlib import Path
import subprocess
import sys
from urllib.request import urlopen


PROC = Path("/proc")
QUERY = ("http://127.0.0.1:7125/printer/objects/query?webhooks=state"
         "&motor_control=motor_ready&print_stats=state&idle_timeout=state"
         "&virtual_sdcard=is_active&pause_resume=is_paused&extruder=target"
         "&heater_bed=target&heater_generic%20chamber_heater=target")
HEATERS = ("extruder", "heater_bed", "heater_generic chamber_heater")


def require_idle():
    with urlopen(QUERY, timeout=2) as response:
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
        if type(target) not in (float, int) or target != 0:
            raise RuntimeError("all heater targets must be zero")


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
            return
    raise RuntimeError("Normal zone memory counters unavailable")


def clear_once():
    if os.sysconf("SC_PAGE_SIZE") != 4096:
        raise RuntimeError("expected 4 KiB pages")
    require_idle()
    snapshot("Before")
    before = page_drops()
    os.sync()
    # Sync can take time. Never assume an earlier check or motor readiness
    # alone still means the printer is idle.
    require_idle()
    (PROC / "sys/vm/drop_caches").write_text("1\n")
    if page_drops() <= before:
        raise RuntimeError("page-cache clear could not be verified")
    snapshot("After ")
    print("Clean page cache cleared once.")


def main():
    import fcntl
    model = subprocess.check_output(["get_sn_mac.sh", "model"], timeout=3).strip()
    if model not in (b"F008", b"F012"):
        raise RuntimeError("unsupported printer model")
    with open("/var/run/k2-page-cache.lock", "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        clear_once()


if __name__ == "__main__":
    if sys.argv[1:] != ["--clear-once"]:
        sys.exit("Expected --clear-once")
    try:
        main()
    except (OSError, RuntimeError, subprocess.SubprocessError, KeyError, TypeError, ValueError) as exc:
        sys.exit("Page-cache maintenance incomplete (%s)" % exc)
