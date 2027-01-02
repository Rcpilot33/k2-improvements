"""Bounded, bed-only warmup during the F021 stock START_PRINT sequence."""
import math

from .k2_m191_settings_editor import SETTINGS, SECTION_NAME, section_for_key, validate_settings


class K2StandardBedAssist:
    MAX_BED = 100.0
    MAX_EXHAUST_TARGET = 45.0
    WARMUP_SECONDS = 900.0
    RESTORE_SECONDS = 900.0

    def __init__(self, config):
        self.printer = config.get_printer()
        self.reactor = self.printer.get_reactor()
        self.gcode = self.printer.lookup_object("gcode")
        self.gcode.register_command("_K2_STANDARD_BED_ASSIST", self.cmd_warmup)

    def get_status(self, eventtime):
        macro = self.printer.lookup_object(SECTION_NAME, None)
        values = getattr(macro, "variables", {})
        return {"version": 1, "enabled": values.get("bed_assist_enabled") == 1
                and values.get("standard_chamber_target", 0) != 0}

    def _check(self, gcmd):
        if self.printer.is_shutdown():
            raise gcmd.error("Printer shut down during bed assist")
        if self.stop.is_cancel_pending():
            raise self.gcode.cancel_error("Bed assist cancelled")
        if self.printer.lookup_object("print_stats").get_status(
                self.reactor.monotonic())["state"] != "printing":
            raise gcmd.error("Bed assist requires an active print")

    def _temperature(self, gcmd, sensor):
        value = sensor.get_status(self.reactor.monotonic())["temperature"]
        if not math.isfinite(value) or value <= 0:
            raise gcmd.error("Bed assist temperature unavailable")
        return value

    def _move(self, gcmd, z):
        self._check(gcmd)
        self.toolhead.manual_move([None, None, z], 10.)
        self.toolhead.wait_moves()
        self._check(gcmd)

    def _run(self, command):
        self.gcode.run_script_from_command(command)

    def _circulate(self, percent):
        pwm = round(percent * 255 / 100)
        self._run("M106 S%d" % pwm)
        self._run("M106 P2 S%d" % pwm)

    def _warm(self, gcmd, settings, target, bed, boost):
        now = self.reactor.monotonic()
        end = now + self.WARMUP_SECONDS
        transition = now
        low = True
        while True:
            self._check(gcmd)
            if bed.get_status(now)["target"] != boost:
                raise gcmd.error("Bed assist interrupted by a change in bed target")
            temp = self._temperature(gcmd, self.chamber)
            if temp >= target:
                if temp > min(self.MAX_EXHAUST_TARGET, target + settings["chamber_wait_max_delta"]):
                    raise gcmd.error("Bed assist exceeded the chamber temperature window")
                gcmd.respond_info("Bed-only warmup reached %.1f C" % temp)
                return
            if now >= end:
                gcmd.respond_info("Bed-only warmup timed out at %.1f C, restoring print temperatures" % temp)
                return
            if now >= transition:
                speed = "circulation_fan_speed" if low else "circulation_fan_high_speed"
                duration = "circulation_fan_low_seconds" if low else "circulation_fan_high_seconds"
                self._circulate(settings[speed])
                transition = now + settings[duration]
                low = not low
            self.toolhead.get_last_move_time()
            now = self.reactor.pause(min(now + 1., transition, end))

    def _settle(self, gcmd, bed, original, tolerance):
        now = self.reactor.monotonic()
        deadline = now + self.RESTORE_SECONDS
        while True:
            self._check(gcmd)
            status = bed.get_status(now)
            if status["target"] != original:
                raise gcmd.error("Bed target changed while restoring print temperature")
            if abs(self._temperature(gcmd, bed) - original) <= tolerance:
                return
            if now >= deadline:
                raise gcmd.error("Bed did not return to print temperature before probing")
            self.toolhead.get_last_move_time()
            now = self.reactor.pause(min(now + 1., deadline))

    def cmd_warmup(self, gcmd):
        lookup = self.printer.lookup_object
        now = self.reactor.monotonic()
        if not self.get_status(now)["enabled"]:
            return
        self.stop = lookup("k2_start_print_fast_stop", None)
        if (not getattr(lookup("gcode_macro _K2_PRO_STOCK_START_PRINT", None), "in_script", False)
                or lookup("gcode_macro _K2_STANDARD", None) is None
                or lookup("prtouch_v3", None) is None or lookup("cartographer", None) is not None
                or self.stop is None or not self.stop.get_status(now)["active"]):
            raise gcmd.error("Bed assist requires the Standard stock startup and Fast Stop")
        self._check(gcmd)
        self.toolhead = lookup("toolhead")
        position = self.toolhead.get_status(now)
        if position["homed_axes"] != "xyz":
            raise gcmd.error("Home all axes before bed assist")
        variables = lookup(SECTION_NAME).variables
        try:
            settings = {key: float(variables[key]) for key, *_ in SETTINGS
                        if section_for_key(key) == SECTION_NAME}
            validate_settings(settings)
        except (KeyError, TypeError, ValueError) as exc:
            raise gcmd.error("Check Standard Bed Assist settings: %s" % exc)
        for key in ("bed_assist_z_height", "bed_restore_z_height"):
            if settings[key] > position["axis_maximum"][2] - 0.5:
                raise gcmd.error("Bed assist Z height exceeds travel")
        target = settings["standard_chamber_target"]
        self.chamber = lookup("temperature_fan chamber_fan")
        previous = self.chamber.get_status(now)["target"]
        if not 0 < previous <= self.MAX_EXHAUST_TARGET:
            raise gcmd.error("Check chamber fan target before bed assist")
        if self._temperature(gcmd, self.chamber) >= target - settings["bed_assist_trigger_delta"]:
            gcmd.respond_info("Chamber within trigger delta, skipping bed assist")
            return
        bed = lookup("heater_bed")
        original = bed.get_status(now)["target"]
        if not 0 < original <= self.MAX_BED or original != gcmd.get_float("BED"):
            raise gcmd.error("Bed assist requires the commanded print bed target up to 100 C")
        increase = settings["bed_assist_degrees_above_commanded"]
        requested = original + increase if increase else settings["bed_assist_bed_target"]
        boost = min(self.MAX_BED, max(original, requested))
        ceiling = min(self.MAX_EXHAUST_TARGET, target + settings["chamber_fan_margin"])
        if any(lookup("output_pin fan%d" % n).get_status(now)["value"] for n in (0, 2)):
            raise gcmd.error("Bed assist requires idle model and side fans")
        exhaust = "SET_TEMPERATURE_FAN_TARGET TEMPERATURE_FAN=chamber_fan TARGET=%s"
        heater = "SET_HEATER_TEMPERATURE HEATER=heater_bed TARGET=%s"
        gcmd.respond_info("Experimental bed assist: bed %.1f C, chamber goal %.1f C, up to 15 min"
                          % (boost, target))
        try:
            self._move(gcmd, settings["bed_assist_z_height"])
            self._run(exhaust % ceiling)
            if boost > original:
                self._run(heater % boost)
            self._warm(gcmd, settings, target, bed, boost)
            self._check(gcmd)
            self._run(heater % original)
            self._run(exhaust % previous)
            self._circulate(0)
            self._move(gcmd, settings["bed_restore_z_height"])
            if boost > original:
                self._run("M106 P2 S%d" % round(settings["bed_restore_side_fan_speed"] * 255 / 100))
            self._settle(gcmd, bed, original, settings["bed_restore_tolerance"])
            self._run("M106 P2 S0")
        except Exception:
            # Do not re-enable heating or move after a cancellation.
            if not self.printer.is_shutdown():
                for command in ("TURN_OFF_HEATERS", "M106 S0", "M106 P2 S0", exhaust % previous):
                    try:
                        self._run(command)
                    except Exception:
                        self.printer.invoke_shutdown("Bed assist cleanup failed")
                        break
            raise


def load_config(config):
    return K2StandardBedAssist(config)
