"""Optional K2 Plus logging and guarded cache maintenance."""
import importlib.util
import logging
import logging.handlers
from pathlib import Path
import threading
import time

STATE = Path("/mnt/UDISK/root/.k2-improvements/installer-state/updater/memory-management")
RESTART_GUARDS = Path("/tmp")
PROC = Path("/proc")
PENDING_RESET = Path("/var/run/k2-memory-firmware-restart")
HANDOFF_SECONDS = 120
PREFIX = ("retries = ", "cmd[", "Tn_data[", "data_send:", "cmd_485_send_data",
          "msg:", "state:", "cmd:", "GET_BOX_STATE")
PROBES = tuple("retries = 0, cmd = 0x%d 0x3 %s" % (address, tail)
               for address in (1, 2) for tail in ("0xff 0xa", "0x0 0xa2"))


class LogBatch:
    """Wrap only this printer's background file handler, under its existing lock."""

    def __init__(self, handler):
        self.handler = handler
        self.original = handler.emit
        self.wake = threading.Event()
        self.thread = threading.Thread(target=self._timer, daemon=True)
        self.pending = []
        self.size = self.deadline = 0
        self.previous = -1
        self.pair = self.active = False

    def start(self):
        h = self.handler
        h.acquire()
        try:
            if (not isinstance(h, logging.handlers.TimedRotatingFileHandler)
                    or "emit" in vars(h) or h.filters or not h.bg_thread.is_alive()):
                raise RuntimeError("Unsupported Klippy log handler")
            self.active = True
            self.thread.start()
            h.emit = self.emit
        finally:
            h.release()

    def _flush(self):
        if not self.pending:
            return
        h = self.handler
        data = "".join(line for line, _ in self.pending)
        records, self.pending = self.pending, []
        self.size = self.deadline = 0
        self.pair = False
        try:
            h.stream.write(data)
            h.flush()
        except Exception:
            self._detach()
            for _, record in records:
                self.original(record)

    def _detach(self):
        self.active = False
        if self.handler.emit == self.emit:
            del self.handler.emit
        self.wake.set()

    def stop(self):
        self.handler.acquire()
        try:
            self._detach()
            self._flush()
        finally:
            self.handler.release()

    def _timer(self):
        while self.active:
            self.handler.acquire()
            try:
                self.wake.clear()
                if not self.active:
                    return
                if self.pending and time.monotonic() >= self.deadline:
                    self._flush()
                delay = max(0., self.deadline - time.monotonic()) if self.pending else None
            finally:
                self.handler.release()
            self.wake.wait(delay)

    def emit(self, record):
        # Handler.handle already owns the lock. Delegate rollovers and all
        # unrecognised messages to the factory handler in their original order.
        try:
            if not self.active or self.handler.shouldRollover(record):
                self._flush()
                self.previous = -1
                return self.original(record)
            now = time.monotonic()
            msg = record.getMessage()
            source = record.name, record.levelno, record.module, record.funcName
            info = (source[:3] == ("root", logging.INFO, "reactor")
                    and source[3] in ("invoke", "_check_timers")
                    and msg.startswith(PREFIX))
            empty = (source == ("root", logging.ERROR, "__init__", "logging_callback")
                     and msg == "b'buf_len = 0x0'" and now - self.previous < .020)
            serial = (source == ("root", logging.WARNING, "threading", "run")
                      and msg.startswith("Serial_485: got") and "#unknown" in msg)
            self.previous = now if info and msg in PROBES else -1
            if self.pending and (now >= self.deadline or (self.pair and not serial)):
                self._flush()
            if info or (empty and self.pending) or (serial and self.pair):
                line = self.handler.format(record) + self.handler.terminator
                length = len(line.encode(self.handler.stream.encoding or "utf-8"))
                if self.size + length > 4096:
                    self._flush()
                if self.active and length <= 4096 and (info or self.pending):
                    if not self.pending:
                        self.deadline = now + .100
                        self.wake.set()
                    self.pair = empty
                    if empty:
                        self.deadline = min(self.deadline, now + .010)
                        self.wake.set()
                    self.pending.append((line, record))
                    self.size += length
                    if self.size == 4096:
                        self._flush()
                    return
            self._flush()
        except Exception:
            self.stop()
        self.original(record)


def protected_restart():
    return any((PROC / guard.suffix[1:]).is_dir()
               for guard in RESTART_GUARDS.glob("k2-memory-protected.*")
               if guard.suffix[1:].isdigit())


def boot_id():
    return (PROC / "sys/kernel/random/boot_id").read_text().strip()


def remember_restart():
    # This event runs on the outgoing Klippy instance, even when the next
    # connection fails before ready. Never let maintenance interrupt a reset.
    try:
        PENDING_RESET.unlink(missing_ok=True)
        if (protected_restart() or not (STATE / "selected").is_dir()
                or not (STATE.parent / "clear-page-cache-after-restart").is_dir()):
            return
        stamp = "%s %d\n" % (boot_id(), time.monotonic_ns())
        with PENDING_RESET.open("x") as pending:
            pending.write(stamp)
    except OSError:
        logging.warning("K2 memory could not save firmware restart request", exc_info=True)


def take_restart():
    # Only the first ready instance owns the request. Failed connections
    # never reach here. Reject partial records and timestamps from other boots.
    try:
        stamp = PENDING_RESET.read_bytes()
        PENDING_RESET.unlink()
        if not stamp.endswith(b"\n"):
            return False
        boot, when = stamp.decode("ascii").split()
        age = time.monotonic_ns() - int(when)
        return boot == boot_id() and 0 <= age <= HANDOFF_SECONDS * 10**9
    except FileNotFoundError:
        return False
    except (OSError, ValueError):
        logging.warning("K2 memory ignored invalid firmware restart request", exc_info=True)
        return False


class MemoryManagement:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.reactor = self.printer.get_reactor()
        self.batch = self.worker = self.timer = None
        self.stop = threading.Event()
        self.helper_ready = False
        self.idle_interval = None
        self.restart_window = None
        self.maintenance_revision = None
        # Capture ownership during configuration, before the protected script
        # can observe readiness, finish its own clear and remove its guard.
        self.start_reason = self.printer.get_start_args().get("start_reason")
        self.protected = protected_restart()
        self.standard_reset = self.start_reason == "firmware_restart" and not self.protected
        self.motion_available = False
        self.quiet_since = None
        self.print_job = self.print_buffer = None
        self.printer.register_event_handler("klippy:firmware_restart", remember_restart)
        self.printer.register_event_handler("klippy:ready", self.ready)
        self.printer.register_event_handler("klippy:disconnect", self.disconnect)
        self.printer.register_event_handler("klippy:shutdown", self.disconnect)
        self.printer.register_event_handler("idle_timeout:printing", self.busy)

    def busy(self, *args):
        self.quiet_since = None

    def ready(self):
        if self.stop.is_set() or self.worker is not None:
            return
        try:
            # A replacement host reports startup even after FIRMWARE_RESTART.
            # Drain the record on ordinary and protected resets too.
            if take_restart() and self.start_reason == "startup" and not self.protected:
                self.standard_reset = True
                logging.info("K2 memory recovered firmware restart request after Klippy reload")
            self.toolhead = self.printer.lookup_object("toolhead")
            self.mutex = self.printer.lookup_object("gcode").get_mutex()
            self.batch = LogBatch(self.printer.bglogger)
            self.batch.start()
            self.timer = self.reactor.register_timer(self.sample, self.reactor.NOW)
            self.worker = threading.Thread(target=self.maintain, daemon=True)
            self.worker.start()
        except Exception:
            self.disconnect()
            logging.exception("K2 memory management unavailable")

    def sample(self, eventtime):
        # Only read Klipper objects on the reactor. The G-code mutex covers
        # macros (including CFS load/unload), even between their moves.
        self.print_job = self.print_buffer = None
        try:
            end, estimated, empty = self.toolhead.check_busy(eventtime)
            stats = self.printer.lookup_object("print_stats")
            state = stats.state
            idle = self.printer.lookup_object("idle_timeout").get_status(eventtime)["state"]
            if (state == "printing" and idle == "Printing" and not self.stop.is_set()
                    and not self.toolhead.G29_flag and stats.print_start_time is not None):
                self.print_buffer = end - estimated
                self.print_job = (stats.filename, stats.print_start_time)
            if (self.stop.is_set() or self.mutex.test() or not empty
                    or not estimated >= end or self.toolhead.G29_flag
                    or state not in ("standby", "complete", "cancelled")
                    or idle not in ("Ready", "Idle")):
                self.quiet_since = None
            else:
                # Account for a short move that finished between samples.
                self.quiet_since = max(self.quiet_since if self.quiet_since is not None
                                       else eventtime, eventtime - (estimated - end))
            self.motion_available = True
        except Exception:
            self.print_job = self.print_buffer = None
            self.motion_available = False
            self.quiet_since = None
        return eventtime + 1.

    def get_status(self, eventtime):
        self.sample(eventtime)
        return {"batching": bool(self.batch and self.batch.active),
                "idle_interval": self.idle_interval,
                "restart_window": self.restart_window,
                "restart_handoff": HANDOFF_SECONDS,
                "maintenance_revision": self.maintenance_revision,
                "print_buffer": self.print_buffer,
                "monitor": bool(self.helper_ready and self.motion_available
                                and self.worker and self.worker.is_alive()
                                and not self.stop.is_set()),
                "stationary": self.quiet_since is not None,
                "quiet_seconds": (eventtime - self.quiet_since
                                  if self.quiet_since is not None else 0.)}

    def maintain(self):
        # The installed helper is independent of a git pull in progress.
        try:
            path = STATE / "page_cache.py"
            spec = importlib.util.spec_from_file_location("k2_cache_helper", str(path))
            helper = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(helper)
            self.idle_interval = helper.INTERVAL
            self.restart_window = helper.RESTART_WINDOW
            self.maintenance_revision = helper.MAINTENANCE_REVISION
            self.helper_ready = True
            helper.monitor(self.stop, lambda: self.quiet_since is not None,
                           lambda: self.print_job, firmware_restart=self.standard_reset,
                           status_clock=self.reactor.monotonic)
        except Exception:
            logging.exception("K2 scheduled maintenance stopped")

    def disconnect(self, *args):
        self.stop.set()
        if self.timer is not None:
            self.reactor.unregister_timer(self.timer)
            self.timer = None
        if self.batch:
            self.batch.stop()


def load_config(config):
    return MemoryManagement(config)
