"""Guarded K2 page-cache maintenance and firmware restart clears."""
from http.client import HTTPException
import json
import math
import os
from pathlib import Path
import re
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
DEFERRED_HISTORY = Path("/var/run/k2-memory-deferred")
MAINTENANCE_REVISION = 7
STATUS_CLOCK = None
INTERVAL = 900
PRINT_INTERVAL = 900
RESTART_WINDOW = 60
KLIPPY_LOG = Path("/mnt/UDISK/printer_data/logs/klippy.log")
EXTRA = "&k2_memory&motion_report=live_velocity,live_extruder_velocity"
PRINT_QUERY = QUERY.replace("print_stats=state", "print_stats").replace(
    "=target", "=target,temperature") + "&k2_memory"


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


def status_time():
    # Creality's reactor uses mymovie.Py_get_monotonic, not Python's clock.
    # Status and Stats timestamps must be compared in the producer's domain.
    if STATUS_CLOCK is None:
        raise RuntimeError("Klipper status clock unavailable")
    return STATUS_CLOCK()


def record_deferred(reason):
    if isinstance(reason, BaseException):
        reason = "%s: %s" % (type(reason).__name__, reason)
    reason = " ".join(str(reason).split())[:240]
    rows = DEFERRED_HISTORY.read_text().splitlines()[-19:] if DEFERRED_HISTORY.exists() else []
    rows.append("%.3f %s deferred %s" % (time.monotonic(), time.strftime("%H:%M:%S"), reason))
    tmp = DEFERRED_HISTORY.with_suffix(".new")
    tmp.write_text("\n".join(rows) + "\n")
    tmp.replace(DEFERRED_HISTORY)


def last_clear(printing=False):
    # Keep an overdue idle clear pending for cooldown. A print clear must
    # still respect recent manual, restart and idle clears.
    for line in reversed(history()):
        fields = line.split()
        if printing or fields[2] != "printing":
            return float(fields[0])
    return 0.


def record(before, after, reason):
    line = "%.3f %s %s %d -> %d" % (time.monotonic(), time.strftime("%H:%M:%S"),
                                     reason, before, after)
    tmp = HISTORY.with_suffix(".new")
    tmp.write_text("\n".join(history()[-19:] + [line]) + "\n")
    tmp.replace(HISTORY)


def enabled():
    return (STATE / "selected").is_dir() and not (STATE / "disabled").exists()


def print_enabled():
    return (STATE / "selected").is_dir() and (STATE / "print-enabled").is_dir()


def restart_enabled():
    return ((STATE / "selected").is_dir()
            and (STATE.parent / "clear-page-cache-after-restart").is_dir())


def print_timing():
    # Use the same two recent Stats samples as the supervised trials. MCU
    # count varies with probe configuration. Never accept a partial sample.
    with KLIPPY_LOG.open("rb") as log:
        log.seek(max(0, log.seek(0, os.SEEK_END) - 32768))
        samples = [line for line in log.read(32768).splitlines(True) if b" Stats " in line][-2:]
    if len(samples) != 2 or not samples[-1].endswith(b"\n"):
        raise RuntimeError("missing Klipper timing")
    previous = None
    for line in samples:
        stamp = float(line.split(b" Stats ")[1].split(b":")[0])
        fields = dict(word.split(b"=", 1) for word in line.split() if b"=" in word)
        mcus = re.findall(rb"(\S+): mcu_awake=", line)
        counters = [re.findall(key + rb"=(\d+)\b", line)
                    for key in (b"bytes_retransmit", b"bytes_invalid", b"stalled_bytes")]
        timing = (int(fields[b"print_stall"]), mcus, counters[0])
        if (not {b"mcu", b"nozzle_mcu"}.issubset(mcus)
                or any(len(group) != len(mcus) for group in counters)
                or any(int(n) for n in counters[1] + counters[2])
                or not 2 <= float(fields[b"buffer_time"]) < math.inf
                or not re.search(rb"\bprint_stats: printing\s", line)
                or (previous and (timing != previous or not 0 < stamp - last_stamp <= 5))):
            raise RuntimeError("unstable Klipper timing")
        previous, last_stamp = timing, stamp
    if not 0 <= status_time() - last_stamp < 5:
        raise RuntimeError("stale Klipper timing")
    return timing


def require_print(job):
    check_disk()
    if subprocess.run(["pidof", "ai_capture", "ffmpeg", "capture"],
                      stdout=subprocess.DEVNULL, timeout=1).returncode != 1:
        raise RuntimeError("camera capture busy or unavailable")
    timing = print_timing()
    with urlopen(PRINT_QUERY, timeout=1) as response:
        data = json.load(response)
    if "error" in data:
        raise RuntimeError("Moonraker could not verify print activity")
    result = data["result"]
    s = result["status"]
    p, activity = s["print_stats"], s["k2_memory"]
    layer, total = p["info"]["current_layer"], p["info"]["total_layer"]
    age = status_time() - result["eventtime"]
    if not 0 <= age < 1:
        raise RuntimeError("unverifiable print status age %.3fs in Klipper clock" % age)
    checks = (
        (s["webhooks"]["state"] == "ready", "Klipper not ready"),
        (s["motor_control"]["motor_ready"] is True, "motors not ready"),
        (s["idle_timeout"]["state"] == "Printing", "idle state not Printing"),
        (p["state"] == "printing", "print state not printing"),
        (s["virtual_sdcard"]["is_active"] is True, "SD print inactive"),
        (s["pause_resume"]["is_paused"] is False, "print paused"),
        (activity["monitor"] is True, "motion monitor unavailable"),
        (activity["batching"] is True, "log batching inactive"),
        (activity["stationary"] is False, "motion not active"),
        (2 <= activity["print_buffer"] < math.inf, "live print buffer below 2s or invalid"),
        (bool(p["filename"]) and p["filename"] == job[0], "print file changed"),
        (abs(result["eventtime"] - p["total_duration"] - job[1]) < 1, "print start changed"),
        (PRINT_INTERVAL <= p["print_duration"] <= p["total_duration"], "print duration not eligible"),
        (type(layer) is int and type(total) is int and 1 < layer < total, "layer not eligible"),
    )
    failed = [reason for passed, reason in checks if not passed]
    if failed:
        raise RuntimeError("waiting for steady printing: " + "; ".join(failed))
    for name in HEATERS:
        target, current = s[name]["target"], s[name]["temperature"]
        if not (type(target) in (int, float) and type(current) in (int, float)
                and 0 <= target < math.inf and math.isfinite(current)
                and (target > 0 or name != "extruder")
                and (not target or abs(current - target) < 4)):
            raise RuntimeError("heater not settled: %s" % name)
    return timing


def check_disk():
    values = {line.split(":")[0]: int(line.split()[1])
              for line in (PROC / "meminfo").read_text().splitlines()
              if line.startswith(("Dirty:", "Writeback:", "Buffers:"))}
    if values["Writeback"]:
        raise RuntimeError("writeback active: %d KiB" % values["Writeback"])
    if values["Dirty"] >= 4096:
        raise RuntimeError("dirty memory: %d KiB; needs less than 4096 KiB" % values["Dirty"])
    if values["Buffers"] < 65536:
        raise RuntimeError("buffers: %d KiB; needs at least 65536 KiB" % values["Buffers"])


def clear_once(managed=False, stop=None, job=None, *, restart_at=None):
    if os.sysconf("SC_PAGE_SIZE") != 4096:
        raise RuntimeError("expected 4 KiB pages")
    reason = "manual/restart"
    if restart_at is not None:
        # Same idle and sync guards as a protected reset, independent of
        # the idle timer and its buffer threshold. Check history under lock.
        if (not managed or stop is None or stop.is_set() or job is not None
                or not restart_enabled() or last_clear(True) >= restart_at):
            return
        reason = "firmware-restart"
    elif job is not None:
        if (not managed or stop is None or stop.is_set() or not print_enabled()
                or time.monotonic() - max(job[1], last_clear(True)) < PRINT_INTERVAL):
            return
        timing = require_print(job)
        reason = "printing"
    elif stop is not None:
        if not enabled() or stop.is_set() or time.monotonic() - last_clear() < INTERVAL:
            return
        check_disk()
        reason = "scheduled"
    if job is None:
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
    if job is not None:
        if stop.is_set() or not print_enabled():
            return
        if require_print(job) != timing:
            raise RuntimeError("Klipper timing changed while syncing writes")
        check_disk()
        if stop.is_set() or not print_enabled():
            return
    else:
        require_idle(managed)
        still_enabled = restart_enabled if restart_at is not None else enabled
        if stop is not None and (stop.is_set() or not still_enabled()):
            return
    try:
        (PROC / "sys/vm/drop_caches").write_text("1\n")
        if page_drops() <= before:
            raise RuntimeError("kernel counter did not advance")
        after = snapshot("After ")
        if managed:
            record(capacity, after, reason)
        print("Clean page cache cleared once.")
    except (OSError, RuntimeError, ValueError, IndexError) as exc:
        raise UnverifiedClear("page-cache clear could not be verified or recorded (%s)" % exc) from exc
    return True


def locked_clear(managed, stop=None, job=None, *, restart_at=None):
    import fcntl
    with open("/var/run/k2-page-cache.lock", "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return clear_once(managed, stop, job, restart_at=restart_at)


def monitor(stop, stationary, print_job=lambda: None, *, firmware_restart=False, status_clock=None):
    global STATUS_CLOCK
    STATUS_CLOCK = status_clock
    last_report = -math.inf

    def deferred(reason):
        nonlocal last_report
        now = time.monotonic()
        if now - last_report < 60:
            return
        last_report = now
        try:
            record_deferred(reason)
        except (OSError, UnicodeError):
            # Diagnostics must not stop the worker or alter retry deadlines.
            pass
    # Independent deadlines, with no backlog after a long print.
    started = time.monotonic()
    due = started + INTERVAL
    print_due = started + PRINT_INTERVAL
    restart_pending = firmware_restart and restart_enabled()
    while not stop.wait(10):
        try:
            job = print_job()
            if restart_pending:
                if (job is not None or time.monotonic() - started > RESTART_WINDOW
                        or not restart_enabled()):
                    restart_pending = False
                elif stationary():
                    # Transient readiness errors retry within the first minute.
                    # A completed attempt (even a skipped one) consumes the reset.
                    if locked_clear(True, stop, restart_at=started):
                        due = time.monotonic() + INTERVAL
                    restart_pending = False
            if job is not None:
                if (time.monotonic() >= max(print_due, job[1] + PRINT_INTERVAL)
                        and print_enabled() and locked_clear(True, stop, job)):
                    print_due = time.monotonic() + PRINT_INTERVAL
                continue
            if time.monotonic() < due or not enabled():
                continue
            due = max(due, last_clear() + INTERVAL)
            if time.monotonic() >= due and not stationary():
                deferred("idle not verified: printer active, paused, busy or status unavailable")
                continue
            if time.monotonic() >= due and locked_clear(True, stop):
                due = time.monotonic() + INTERVAL
        except UnverifiedClear as exc:
            deferred(exc)
            restart_pending = False
            print_due = time.monotonic() + PRINT_INTERVAL
            due = time.monotonic() + INTERVAL
        except (OSError, RuntimeError, KeyError, TypeError, ValueError, IndexError,
                HTTPException, OverflowError, subprocess.SubprocessError) as exc:
            deferred(exc)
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
    if (state["monitor"] is not True or state["batching"] is not True
            or "print_buffer" not in state):
        raise RuntimeError("memory management did not start")
    if state.get("idle_interval") != INTERVAL:
        raise RuntimeError("running idle interval does not match the installed helper")
    if state.get("restart_window") != RESTART_WINDOW:
        raise RuntimeError("running worker lacks the firmware restart clear window")
    if state.get("restart_handoff") != 120:
        raise RuntimeError("running worker lacks firmware restart handoff across Klippy reloads")
    if state.get("maintenance_revision") != MAINTENANCE_REVISION:
        raise RuntimeError("running worker lacks Klipper-clock maintenance and deferral history")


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
            print("\nDeferred maintenance (at most once per minute; does not reset cooldown):")
            print(DEFERRED_HISTORY.read_text().rstrip() if DEFERRED_HISTORY.exists()
                  else "No recorded deferrals this boot.")
        elif sys.argv[1:] == ["--verify"]:
            verify()
        else:
            sys.exit("Unknown page cache operation")
    except (OSError, RuntimeError, subprocess.SubprocessError, KeyError, TypeError, ValueError) as exc:
        sys.exit("Page-cache maintenance incomplete (%s)" % exc)
