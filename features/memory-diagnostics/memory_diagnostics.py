# Low-overhead memory and fragmentation recorder for constrained K2 hosts.

from collections import deque, namedtuple
import mmap
import os
import queue
import threading
import time


MEMINFO_KEYS = (
    "MemTotal", "MemFree", "MemAvailable", "Buffers", "Cached",
    "SReclaimable", "Shmem", "SwapTotal", "SwapFree",
    "AnonPages", "Slab", "SUnreclaim", "CmaFree", "Dirty",
)


def read_key_values(path, wanted):
    values = {}
    with open(path, "r") as handle:
        for raw_line in handle:
            # meminfo/status use "key: value", vmstat uses "key value".
            fields = raw_line.split(None, 2)
            if len(fields) < 2:
                continue
            name = fields[0].rstrip(":")
            if name in wanted:
                try:
                    values[name] = int(fields[1])
                except ValueError:
                    pass
    return values


def read_buddyinfo(path="/proc/buddyinfo"):
    zones = []
    with open(path, "r") as handle:
        for raw_line in handle:
            fields = raw_line.replace(",", "").split()
            if "zone" not in fields:
                continue
            index = fields.index("zone")
            if len(fields) <= index + 2:
                continue
            zone = fields[index + 1]
            counts = fields[index + 2:]
            if counts and all(value.isdigit() for value in counts):
                zones.append("%s:%s" % (zone, ",".join(counts)))
    return ";".join(zones) or "unavailable"


def read_pagetypeinfo(path="/proc/pagetypeinfo", zone_name="Normal"):
    types = []
    try:
        handle = open(path, "r")
    except OSError:
        return "unavailable"
    with handle:
        for raw_line in handle:
            fields = raw_line.replace(",", "").split()
            if "zone" not in fields or "type" not in fields:
                continue
            zone_index = fields.index("zone")
            type_index = fields.index("type")
            if len(fields) <= type_index + 2 or fields[zone_index + 1] != zone_name:
                continue
            migrate_type = fields[type_index + 1]
            counts = fields[type_index + 2:]
            if counts and all(value.isdigit() for value in counts):
                types.append("%s:%s" % (migrate_type, ",".join(counts)))
    return ";".join(types) or "unavailable"


def read_process_rss(proc_root="/proc", limit=10):
    processes = []
    for entry in os.listdir(proc_root):
        if not entry.isdigit():
            continue
        name = None
        rss = None
        try:
            with open(os.path.join(proc_root, entry, "status"), "r") as handle:
                for raw_line in handle:
                    if raw_line.startswith("Name:"):
                        name = raw_line.split(":", 1)[1].strip()
                    elif raw_line.startswith("VmRSS:"):
                        fields = raw_line.split()
                        if len(fields) >= 2:
                            rss = int(fields[1])
                    if name is not None and rss is not None:
                        break
        except (OSError, ValueError):
            continue
        if name is not None and rss is not None:
            processes.append((rss, int(entry), name.replace(" ", "_")))
    processes.sort(reverse=True)
    return processes[:limit]


def format_processes(processes):
    return ",".join(
        "%s[%d]:%dkB" % (name, pid, rss)
        for rss, pid, name in processes
    ) or "none"


# Only the recorder thread touches this state. Keep a short history of free
# lists, not a stream of high-frequency samples on the printer's flash.
FreeList = namedtuple("FreeList", "time capacity larger free_kb")
Task = namedtuple("Task", "pid start name parent rss_kb minor")
VM_KEYS = ("pgalloc_normal", "pgfree", "pgscan_direct", "pgscan_kswapd",
           "pgsteal_direct", "pgsteal_kswapd", "allocstall_normal", "oom_kill",
           "pgmigrate_success", "pgmigrate_fail")
CAMERA_TASKS = ("ai_capture", "capture", "ffmpeg")


def normal_free_list(now, buddy, page_kb):
    rows = [zone.split(":", 1)[1] for zone in buddy.split(";")
            if zone.startswith("Normal:")]
    if not rows:
        return None
    free = capacity = larger = 0
    for row in rows:
        for order, count in enumerate(map(int, row.split(","))):
            size = page_kb << order
            free += count * size
            if size >= 16:
                capacity += count * (size // 16)
            if size > 16:
                larger += count
    return FreeList(now, capacity, larger, free)


def task_stat(root, pid, page_kb):
    # comm can contain spaces and parentheses. Field 22 distinguishes PID reuse.
    try:
        with open(os.path.join(root, str(pid), "stat"), "rb") as handle:
            label, rest = handle.read(4096).rsplit(b")", 1)
        fields = rest.split()
        if fields[0] in (b"Z", b"X"):
            return None
        name = label.split(b"(", 1)[1].decode("ascii", "replace")
        name = "".join(c if c.isalnum() or c in "-_." else "_" for c in name)
        return Task(pid, int(fields[19]), name, int(fields[1]),
                    int(fields[21]) * page_kb, int(fields[7]))
    except (OSError, IndexError, ValueError):
        return None


def optional_counters(path, keys):
    try:
        return read_key_values(path, keys)
    except OSError:
        return {}


def geometry(point, prefix=""):
    if point is None:
        return prefix + "cap16=unknown"
    return ("%scap16=%d %sgt16=%d %sbuddy_kb=%d" %
            (prefix, point.capacity, prefix, point.larger, prefix, point.free_kb))


class Activity:
    def __init__(self, key, now, before, point):
        self.key = key
        self.started = now
        self.before = before
        self.low = point
        self.peak_rss = self.peak_private = self.peak_pss = -1
        self.peak_at = now
        self.first_minor = None
        self.faults = 0
        self.next_rollup = 0
        self.peak_anon = -1

    def observe(self, point, anon):
        self.peak_anon = max(self.peak_anon, anon)
        if point and (not self.low or point.capacity < self.low.capacity):
            self.low = point

    def observe_task(self, now, task, root, page_kb):
        if task.rss_kb > self.peak_rss:
            self.peak_rss = task.rss_kb
            self.peak_at = now
        if self.first_minor is None:
            self.first_minor = task.minor
        self.faults = task.minor - self.first_minor
        if now < self.next_rollup:
            return
        self.next_rollup = now + (1. if now - self.started < 30 else 60.)
        # Do not fall back to a full smaps walk on kernels without rollup.
        stats = optional_counters(os.path.join(root, str(task.pid), "smaps_rollup"),
                                  ("Private_Clean", "Private_Dirty", "Pss"))
        if not stats:
            return
        same = task_stat(root, task.pid, page_kb)
        if not same or (same.start, same.name) != (task.start, task.name):
            return
        self.peak_pss = max(self.peak_pss, stats.get("Pss", -1))
        if "Private_Clean" in stats and "Private_Dirty" in stats:
            self.peak_private = max(self.peak_private,
                                    stats["Private_Clean"] + stats["Private_Dirty"])

    def summary(self):
        return ("%s %s low_at=%.3f peak_rss_kb=%d peak_at=%.3f peak_private_kb=%d "
                "peak_pss_kb=%d minor_delta=%d peak_anon_kb=%d" %
                (geometry(self.before, "pre_"), geometry(self.low, "low_"),
                 self.low.time if self.low else -1, self.peak_rss, self.peak_at,
                 self.peak_private, self.peak_pss, self.faults, self.peak_anon))


class FragmentationMonitor:
    """Poll cheap counters between the existing full snapshots."""
    def __init__(self, root="/proc", page_kb=None):
        self.root = root
        self.page_kb = page_kb or mmap.PAGESIZE // 1024
        self.history = deque(maxlen=24)
        self.active = {}
        self.recovery = deque(maxlen=8)
        self.known = None
        self.retry = set()
        self.next_scan = self.next_memory = self.next_drop = self.next_zero = 0.
        self.anon = -1
        self.previous = None
        self.reset_interval()

    def reset_interval(self):
        self.low = None
        self.max_gap = self.samples = self.zeros = self.dropped = 0

    def interval_fields(self):
        return ("%s low_at=%.3f samples=%d zeros=%d max_gap_ms=%d skipped=%d" %
                (geometry(self.low, "low_"), self.low.time if self.low else -1,
                 self.samples, self.zeros, int(self.max_gap * 1000), self.dropped))

    def fast(self, now):
        return any(now - activity.started < 30 for activity in self.active.values())

    def watched(self):
        labels = []
        for activity in self.active.values():
            pid, start, name = activity.key
            labels.append("%s[%d]@%d:%d" % (name, pid, start, activity.peak_rss))
        return ",".join(labels) or "none"

    def discover(self, now):
        if now < self.next_scan:
            return {}
        self.next_scan = now + .5
        pids = {int(p) for p in os.listdir(self.root) if p.isdigit()}
        if self.known is None:
            self.known = pids
            return {}
        # Retry once to catch fork followed by exec without repeatedly opening
        # every long-lived process. Bound work even during a process storm.
        new = pids - self.known
        candidates = new | (self.retry & pids)
        self.known = pids
        self.retry = new
        found = {}
        self.dropped += max(0, len(candidates) - 32)
        for pid in sorted(candidates)[:32]:
            task = task_stat(self.root, pid, self.page_kb)
            if task and (task.parent == os.getpid() or task.name in CAMERA_TASKS):
                found[pid] = task
        return found

    def tick(self, now):
        point = normal_free_list(now, read_buddyinfo(
            os.path.join(self.root, "buddyinfo")), self.page_kb)
        if self.previous is not None:
            self.max_gap = max(self.max_gap, now - self.previous)
        self.previous = now
        if point:
            self.samples += 1
            self.zeros += int(point.capacity == 0)
            if not self.low or point.capacity < self.low.capacity:
                self.low = point
        while self.history and now - self.history[0].time > 2.:
            self.history.popleft()
        before = self.history[0] if self.history else None
        last = self.history[-1] if self.history else None
        if point:
            self.history.append(point)

        events = []
        found = self.discover(now)
        for pid, activity in list(self.active.items()):
            task = found.get(pid) or task_stat(self.root, pid, self.page_kb)
            if task and (task.pid, task.start, task.name) == activity.key:
                activity.observe_task(now, task, self.root, self.page_kb)
                found.pop(pid, None)
                continue
            del self.active[pid]
            events.append(("exit", activity, activity.summary()))
            self.follow(now, activity)
            if task and (task.parent == os.getpid() or task.name in CAMERA_TASKS):
                found[pid] = task

        for pid, task in found.items():
            if len(self.active) >= 8:
                self.dropped += 1
                continue
            activity = Activity((pid, task.start, task.name), now, before, point)
            self.active[pid] = activity
            activity.observe_task(now, task, self.root, self.page_kb)
            events.append(("start", activity, "ppid=%d %s" %
                           (task.parent, geometry(before, "pre_"))))

        # Also catch a collapse with no identifiable child. Rate-limit writes,
        # while retaining every sampled zero in the interval counter.
        # A preceding partial drop must not suppress the first zero if Klippy
        # dies before the next periodic record or child exit.
        zero = (point and not point.capacity and now >= self.next_zero and
                (not last or last.capacity))
        halved = (point and before and before.capacity >= 32 and
                  point.capacity * 2 <= before.capacity and now >= self.next_drop)
        if zero or halved:
            self.next_drop = now + 10.
            if zero:
                self.next_zero = self.next_drop
            drop = Activity((0, 0, "allocator"), now, before, point)
            events.append(("drop", drop, "%s watched=%s" %
                           (geometry(before, "pre_"), self.watched())))
            if not self.active:
                self.follow(now, drop)

        for entry in list(self.recovery):
            ended, activity, delays = entry
            if now - ended >= delays[0]:
                delay = delays.popleft()
                events.append(("recovery", activity, "target_s=%d elapsed_s=%.2f %s" %
                               (delay, now - ended, geometry(activity.before, "pre_"))))
                if not delays:
                    self.recovery.remove(entry)

        if events or (self.active and now >= self.next_memory):
            self.next_memory = now + (.5 if self.fast(now) else 5.)
            mem = optional_counters(os.path.join(self.root, "meminfo"), MEMINFO_KEYS)
            self.anon = mem.get("AnonPages", -1)
        for activity in self.active.values():
            activity.observe(point, self.anon)
        if not events:
            return []
        vm = optional_counters(os.path.join(self.root, "vmstat"), VM_KEYS)
        rss = optional_counters(os.path.join(self.root, "self/status"), ("VmRSS",))
        context = "%s klippy_rss=%d %s" % (
            geometry(point), rss.get("VmRSS", -1), format_counters(mem, vm))
        return [("uptime=%.3f reason=%s pid=%d start_ticks=%d name=%s "
                 "first_seen=%.3f %s %s") %
                (now, reason, *activity.key, activity.started, extra, context)
                for reason, activity, extra in events]

    def follow(self, now, activity):
        if len(self.recovery) == self.recovery.maxlen:
            self.dropped += 1
        self.recovery.append((now, activity, deque((10, 60, 300))))


def format_counters(memory, vm):
    return " ".join("%s=%d" % (key.lower(), values.get(key, -1))
                    for values, keys in ((memory, MEMINFO_KEYS), (vm, VM_KEYS))
                    for key in keys)


class MemoryDiagnostics:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.reactor = self.printer.get_reactor()
        self.interval = config.getfloat("interval", 10.0, minval=5.0)
        self.process_interval = config.getfloat(
            "process_interval", 60.0, minval=self.interval)
        self.log_path = config.get(
            "log_path",
            "/mnt/UDISK/printer_data/logs/memory-diagnostics.log",
        )
        self.max_bytes = config.getint(
            "max_bytes", 2 * 1024 * 1024, minval=64 * 1024)
        self.backups = config.getint("backups", 3, minval=1, maxval=10)
        self.process_limit = config.getint(
            "process_limit", 10, minval=1, maxval=50)
        self.last_process_sample = -self.process_interval
        self.last_print_state = None
        self.last_status = {}
        self.failure_reported = False
        self.monitor = FragmentationMonitor()
        self.pending_samples = queue.Queue(maxsize=1)
        self.worker = threading.Thread(
            target=self._worker_loop,
            name="k2-memory-diagnostics",
            daemon=True,
        )
        self.worker.start()
        self.timer = self.reactor.register_timer(self._sample, self.reactor.NOW)
        self.printer.register_event_handler("klippy:disconnect", self._disconnect)

    def _disconnect(self):
        self.reactor.unregister_timer(self.timer)
        # Discard any queued sample. A worker already writing a sample exits
        # as soon as it finishes, even if the bounded join expires.
        try:
            self.pending_samples.get_nowait()
        except queue.Empty:
            pass
        else:
            self.pending_samples.task_done()
        self.pending_samples.put_nowait(None)
        self.worker.join(timeout=0.25)

    def get_status(self, eventtime):
        return dict(self.last_status)

    def _rotate(self, incoming):
        try:
            if os.path.getsize(self.log_path) + incoming <= self.max_bytes:
                return
        except FileNotFoundError:
            return
        oldest = "%s.%d" % (self.log_path, self.backups)
        try:
            os.unlink(oldest)
        except FileNotFoundError:
            pass
        for number in range(self.backups - 1, 0, -1):
            source = "%s.%d" % (self.log_path, number)
            destination = "%s.%d" % (self.log_path, number + 1)
            try:
                os.replace(source, destination)
            except FileNotFoundError:
                pass
        os.replace(self.log_path, self.log_path + ".1")

    def _print_state(self, eventtime):
        print_stats = self.printer.lookup_object("print_stats", None)
        if print_stats is None:
            return "unavailable"
        try:
            return str(print_stats.get_status(eventtime).get("state", "unknown"))
        except Exception:
            return "error"

    def _write(self, line):
        directory = os.path.dirname(self.log_path)
        if directory and not os.path.isdir(directory):
            os.makedirs(directory)
        data = (line + "\n").encode("utf-8")
        self._rotate(len(data))
        with open(self.log_path, "ab") as handle:
            handle.write(data)

    def _collect_sample(self, eventtime, print_state):
        try:
            memory = read_key_values("/proc/meminfo", MEMINFO_KEYS)
            self_rss = read_key_values("/proc/self/status", ("VmRSS",)).get(
                "VmRSS", -1)
            state_changed = self.last_print_state is not None and \
                print_state != self.last_print_state
            reason = "state:%s>%s" % (self.last_print_state, print_state) \
                if state_changed else "periodic"
            fields = [
                time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                "uptime=%.1f" % eventtime,
                "reason=%s" % reason,
                "print=%s" % print_state.replace(" ", "_"),
            ]
            fields.append(format_counters(memory, optional_counters("/proc/vmstat", VM_KEYS)))
            buddy = read_buddyinfo()
            fields.extend((
                "klippy_rss=%d" % self_rss,
                "buddy=%s" % buddy,
                geometry(normal_free_list(eventtime, buddy, self.monitor.page_kb)),
                self.monitor.interval_fields(),
                "watched=%s" % self.monitor.watched(),
            ))
            include_processes = state_changed or \
                eventtime - self.last_process_sample >= self.process_interval
            if include_processes:
                fields.append("pagetype=%s" % read_pagetypeinfo())
                fields.append(
                    "top=%s" % format_processes(
                        read_process_rss(limit=self.process_limit)))
                self.last_process_sample = eventtime
            self._write(" ".join(fields))
            self.monitor.reset_interval()
            self.last_status = {
                "mem_available_kb": memory.get("MemAvailable", -1),
                "klippy_rss_kb": self_rss,
                "print_state": print_state,
                "last_sample_uptime": eventtime,
                "log_path": self.log_path,
            }
            self.last_print_state = print_state
            self.failure_reported = False
        except Exception as err:
            if not self.failure_reported:
                try:
                    self._write(
                        "%s uptime=%.1f reason=recorder_error error=%s" % (
                            time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                            eventtime,
                            str(err).replace("\n", " "),
                        ))
                except Exception:
                    pass
                self.failure_reported = True

    def _worker_loop(self):
        deadline = time.monotonic() + .25
        retry = False
        while True:
            try:
                sample = self.pending_samples.get(timeout=max(0., deadline - time.monotonic()))
            except queue.Empty:
                now = time.monotonic()
                try:
                    for event in self.monitor.tick(now):
                        self._write(time.strftime("%Y-%m-%dT%H:%M:%S%z ") + event)
                    retry = False
                except Exception as err:
                    # Keep ordinary snapshots alive on incomplete procfs builds.
                    if not retry:
                        try:
                            self._write("%s reason=monitor_error error=%s" %
                                        (time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                                         str(err).replace("\n", " ")))
                        except OSError:
                            pass
                    retry = True
                # Never catch up missed ticks. Back off under load.
                done = time.monotonic()
                period = .1 if self.monitor.fast(now) else .25
                deadline = done + (5. if retry else max(period - (done - now),
                                                         4 * (done - now)))
                continue
            try:
                if sample is None:
                    return
                self._collect_sample(*sample)
            finally:
                self.pending_samples.task_done()

    def _sample(self, eventtime):
        # Klipper timer callbacks execute on the motion reactor. Keep this path
        # bounded: capture only the in-memory print state and let the worker do
        # all procfs traversal, flash writes, rotation, and formatting.
        print_state = self._print_state(eventtime)
        try:
            self.pending_samples.put_nowait((eventtime, print_state))
        except queue.Full:
            pass
        return eventtime + self.interval


def load_config(config):
    return MemoryDiagnostics(config)
