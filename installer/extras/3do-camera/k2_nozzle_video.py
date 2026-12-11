"""Manage the optional 3DO camera stream independently of print G-code."""
import logging
import os
from pathlib import Path
import subprocess

SERVICE = "/etc/init.d/k2-nozzle-video"
REQUEST = Path("/var/run/k2-nozzle-video.request")
PIDFILE = Path("/var/run/k2-nozzle-video.pid")


class NozzleVideo:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.reactor = self.printer.get_reactor()
        self.gcode = self.printer.lookup_object("gcode")
        cfg_dir = Path(self.printer.get_start_args()["config_file"]).parent
        self.mode_file = cfg_dir / "custom" / ".3do-video-mode"
        self.mode = "manual"
        try:
            if self.mode_file.read_text().strip() == "auto":
                self.mode = "auto"
        except FileNotFoundError:
            pass
        except (OSError, UnicodeError):
            logging.warning("Could not read 3DO video mode; starting in manual mode")
        self.manual_on = False
        self.requested = None
        self.reload_process = None
        self.running = False
        self.retry_at = 0.
        self.print_stats = None
        self.timer = self.reactor.register_timer(self._tick)
        self.gcode.register_command("K2_NOZZLE_VIDEO", self.command)
        self.printer.register_event_handler("klippy:ready", self.ready)
        self.printer.register_event_handler("klippy:shutdown", self.close)
        self.printer.register_event_handler("klippy:disconnect", self.close)

    def ready(self):
        self.print_stats = self.printer.lookup_object("print_stats", None)
        self.reactor.update_timer(self.timer, self.reactor.NOW)

    def close(self):
        self.reactor.update_timer(self.timer, self.reactor.NEVER)
        self._request(False)

    def _request(self, wanted):
        try:
            if wanted:
                tmp = REQUEST.with_suffix(".%d" % os.getpid())
                tmp.write_text("%d\n" % os.getpid())
                tmp.replace(REQUEST)
            else:
                try:
                    REQUEST.unlink()
                except FileNotFoundError:
                    pass
            self.reload_process = subprocess.Popen([SERVICE, "reload"],
                                                   stdin=subprocess.DEVNULL)
            self.requested = wanted
        except OSError as exc:
            self.requested = None
            logging.warning("3DO video service request failed: %s", exc)

    def _is_running(self):
        try:
            pid = int(PIDFILE.read_text().strip())
            return os.readlink("/proc/%d/exe" % pid) == "/mnt/UDISK/bin/k2-ustreamer"
        except (OSError, ValueError):
            return False

    def _tick(self, now):
        wanted = self.manual_on
        if self.mode == "auto":
            state = self.print_stats.get_status(now)["state"] if self.print_stats else "standby"
            wanted = state in ("printing", "paused")
        if self.reload_process is not None:
            result = self.reload_process.poll()
            if result is not None:
                self.reload_process = None
                if result:
                    logging.warning("3DO video service reload exited %s", result)
                    self.requested = None
        if self.requested != wanted and (self.requested is not None or now >= self.retry_at):
            self._request(wanted)
            self.retry_at = now + 5.
        self.running = self._is_running()
        if (self.mode == "manual" and self.requested is False and
                self.reload_process is None and not self.running):
            return self.reactor.NEVER
        return now + 1.

    def get_status(self, eventtime):
        return {"mode": self.mode, "running": self.running}

    def command(self, gcmd):
        action = gcmd.get("ACTION").lower()
        if action == "mode":
            selected = gcmd.get("MODE", "toggle").lower()
            if selected == "toggle":
                selected = "auto" if self.mode == "manual" else "manual"
            if selected not in ("auto", "manual"):
                raise gcmd.error("Video mode must be MANUAL or AUTO")
            if selected != self.mode:
                try:
                    tmp = self.mode_file.with_suffix(".tmp")
                    tmp.write_text(selected + "\n")
                    tmp.replace(self.mode_file)
                except OSError as exc:
                    raise gcmd.error("Could not save 3DO video mode: %s" % exc)
                self.manual_on = self.get_status(0.)["running"]
                self.mode = selected
        elif action in ("start", "stop"):
            if self.mode != "manual":
                gcmd.respond_info("Auto follows the print. Select Manual for Start/Stop Video.")
                return
            self.manual_on = action == "start"
        elif action != "status":
            raise gcmd.error("Unknown 3DO video action")
        if action != "status":
            self.retry_at = 0.
            self.reactor.update_timer(self.timer, self.reactor.NOW)
        if action == "status":
            state = "running" if self.get_status(0.)["running"] else "stopped"
            gcmd.respond_info("3DO video: %s mode, stream process %s." % (self.mode.upper(), state))
        elif action == "mode":
            gcmd.respond_info("3DO video mode: %s" % self.mode.upper())
        else:
            gcmd.respond_info("3DO video: %s requested." % action)


def load_config(config):
    return NozzleVideo(config)
