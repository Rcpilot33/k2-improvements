"""K2 Plus one-shot cache clearing after an opted-in firmware restart."""
import importlib.util
import logging
from pathlib import Path
import threading
import time

STATE = Path("/mnt/UDISK/root/.k2-improvements/installer-state/updater/memory-management")
RESTART_GUARDS = Path("/tmp")
PROC = Path("/proc")
PENDING_RESET = Path("/var/run/k2-memory-firmware-restart")
HANDOFF_SECONDS = 120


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
        self.worker = self.timer = None
        self.stop = threading.Event()
        self.loaded = False
        # Capture ownership during configuration, before the protected script
        # can observe readiness, finish its own clear and remove its guard.
        self.start_reason = self.printer.get_start_args().get("start_reason")
        self.protected = protected_restart()
        self.standard_reset = self.start_reason == "firmware_restart" and not self.protected
        self.quiet_since = None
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
            self.loaded = True
            if (not self.standard_reset or not (STATE / "selected").is_dir()
                    or not (STATE.parent / "clear-page-cache-after-restart").is_dir()):
                return
            self.timer = self.reactor.register_timer(self.sample, self.reactor.NOW)
            self.worker = threading.Thread(target=self.maintain, daemon=True)
            self.worker.start()
        except Exception:
            self.disconnect()
            logging.exception("K2 memory management unavailable")

    def sample(self, eventtime):
        # Only read Klipper objects on the reactor. The G-code mutex covers
        # macros (including CFS load/unload), even between their moves.
        try:
            end, estimated, empty = self.toolhead.check_busy(eventtime)
            stats = self.printer.lookup_object("print_stats")
            state = stats.state
            idle = self.printer.lookup_object("idle_timeout").get_status(eventtime)["state"]
            if (self.stop.is_set() or self.mutex.test() or not empty
                    or not estimated >= end or self.toolhead.G29_flag
                    or state not in ("standby", "complete", "cancelled")
                    or idle not in ("Ready", "Idle")):
                self.quiet_since = None
            else:
                # Account for a short move that finished between samples.
                self.quiet_since = max(self.quiet_since if self.quiet_since is not None
                                       else eventtime, eventtime - (estimated - end))
        except Exception:
            self.quiet_since = None
        if self.worker and not self.worker.is_alive():
            self.timer = None
            return self.reactor.NEVER
        return eventtime + 1.

    def get_status(self, eventtime):
        self.sample(eventtime)
        return {"restart_only": self.loaded and not self.stop.is_set(),
                "maintenance_revision": 8,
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
            helper.monitor(self.stop)
        except Exception:
            logging.exception("K2 firmware restart clear stopped")

    def disconnect(self, *args):
        self.stop.set()
        if self.timer is not None:
            self.reactor.unregister_timer(self.timer)
            self.timer = None


def load_config(config):
    return MemoryManagement(config)
