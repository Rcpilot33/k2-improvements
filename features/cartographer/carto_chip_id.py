"""Read the Cartographer accelerometer ID and identify supported firmware builds."""
import logging


class CartoChipId:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.mcu = self.printer.lookup_object("mcu cartographer", None)
        self.transfer = None
        self.reading = False
        self.last_known = {}
        if self.mcu is not None:
            self.mcu.register_config_callback(self.build_config)
            self.printer.register_event_handler("klippy:ready", self.schedule_refresh)
            self.printer.register_event_handler(
                self.mcu.get_non_critical_disconnect_event_name(), self.clear_status)
            self.printer.register_event_handler(
                self.mcu.get_non_critical_reconnect_event_name(), self.schedule_refresh)
        self.printer.lookup_object("webhooks").register_endpoint(
            "carto_chip_id/read", self.handle_read)
        self.printer.lookup_object("webhooks").register_endpoint(
            "carto_chip_id/firmware", self.handle_firmware)
        self.printer.lookup_object("gcode").register_command(
            "CARTO_CHIP_ID", self.cmd_read, desc="Read the Cartographer accelerometer ID")

    def clear_status(self):
        # In-flight reads keep a reference to the old connection's dictionary.
        self.last_known = {}

    def schedule_refresh(self):
        self.printer.get_reactor().register_callback(self.refresh_status)

    def refresh_status(self, eventtime):
        # Populate the display before the first print even if no menu was opened.
        try:
            self.read()
            self.firmware_variant()
        except Exception:
            logging.exception("Unable to refresh Cartographer identification")

    def handle_firmware(self, request):
        request.send({"variant": self.firmware_variant()})

    def firmware_variant(self):
        if self.mcu is None or self.printer.get_state_message()[1] != "ready":
            return None
        status = self.mcu.get_status()
        if (status.get("non_critical_disconnected") or status.get("mcu_version") != "CARTOGRAPHER 6.3.0"
                or self.mcu.get_constants().get("MCU") != "stm32g431xx"):
            return None
        now = self.printer.get_reactor().monotonic()
        stats = self.printer.lookup_object("print_stats").get_status(now)
        connection = self.last_known
        if self.reading or stats["state"] in ("printing", "paused"):
            return connection.get("variant")
        # The bundled 8 KiB-offset builds differ at offsets 0x4DBA and 0x4DBE.
        # Compare the enclosing aligned words, including the adjacent instructions.
        command = "debug_read order=%c addr=%u"
        if self.mcu.try_lookup_command(command) is None:
            return None
        self.reading = True
        try:
            query = self.mcu.lookup_query_command(command, "debug_result val=%u")
            signature = tuple(query.send([2, address])["val"] for address in (0x08006DB8, 0x08006DBC))
        except self.printer.command_error:
            return self.last_known.get("variant") if connection is self.last_known else None
        finally:
            self.reading = False
        if connection is not self.last_known or self.mcu.get_status().get("non_critical_disconnected"):
            return None
        variant = {(0x23A6F503, 0x33202001): "Full", (0x2326F503, 0x33402001): "Lite"}.get(signature)
        connection["variant"] = variant
        return variant

    def build_config(self):
        self.clear_status()
        self.transfer = None
        version = self.mcu.get_status().get("mcu_version")
        if self.mcu.get_constants().get("MCU") != "stm32g431xx":
            return
        pins = self.printer.lookup_object("pins")
        resolver = pins.get_pin_resolver("cartographer")
        for pin in ("PA13", "PA14"):
            owner = pins.active_pins.get("cartographer:" + pin)
            if owner and owner["share_type"] != "carto_chip_id":
                return
        if version in ("CARTOGRAPHER v4 6.2.0", "CARTOGRAPHER v4 6.2.0 Lite"):
            if any(pin in resolver.reserved for pin in ("PA13", "PA14")):
                return
            scl = pins.lookup_pin("cartographer:PA13", share_type="carto_chip_id")["pin"]
            sda = pins.lookup_pin("cartographer:PA14", share_type="carto_chip_id")["pin"]
            ticks = self.mcu.seconds_to_clock(0.000005)
            bus_config = "scl_pin=%s sda_pin=%s pulse_ticks=%d" % (scl, sda, ticks)
            setup = "i2c_set_sw_bus"
        elif version == "CARTOGRAPHER 6.3.0":
            # Share the named hardware bus with a configured LIS2DW driver.
            from . import bus
            name = "i2c1_PA13_PA14"
            if name not in self.mcu.get_enumerations().get("i2c_bus", {}):
                return
            if any(resolver.reserved.get(pin, name) != name for pin in ("PA13", "PA14")):
                return
            bus.resolve_bus_name(self.mcu, "i2c_bus", name)
            bus_config = "i2c_bus=%s rate=100000" % name
            setup = "i2c_set_bus"
        else:
            return
        self.oid = self.mcu.create_oid()
        self.transfer = self.mcu.lookup_query_command(
            "i2c_transfer oid=%c write=%*s read_len=%u",
            "i2c_response oid=%c i2c_bus_status=%c response=%*s",
            oid=self.oid, cq=self.mcu.alloc_command_queue())
        self.mcu.add_config_cmd("config_i2c oid=%d" % self.oid)
        self.mcu.add_config_cmd("%s oid=%d %s address=25" % (setup, self.oid, bus_config))

    def read(self):
        if (self.transfer is None or self.mcu.get_status().get("non_critical_disconnected")
                or self.printer.get_state_message()[1] != "ready"):
            return {"status": "unavailable"}
        now = self.printer.get_reactor().monotonic()
        stats = self.printer.lookup_object("print_stats").get_status(now)
        if self.reading or stats["state"] in ("printing", "paused"):
            return {"status": "busy"}
        transfer = self.transfer
        connection = self.last_known
        self.reading = True
        try:
            result = transfer.send([self.oid, [0x0f], 1])
        except self.printer.command_error:
            return {"status": "read failed"}
        finally:
            self.reading = False
        if (connection is not self.last_known or transfer is not self.transfer
                or self.mcu.get_status().get("non_critical_disconnected")):
            return {"status": "unavailable"}
        status = result["i2c_bus_status"]
        data = bytearray(result["response"])
        if status not in ("SUCCESS", 0) or len(data) != 1:
            return {"status": "inconclusive", "bus": status, "bytes": len(data)}
        connection["who_am_i"] = data[0]
        return {"status": "ok", "who_am_i": data[0]}

    def handle_read(self, request):
        result = self.read()
        if result["status"] in ("busy", "inconclusive", "read failed"):
            result["last_known_who_am_i"] = self.last_known.get("who_am_i")
        request.send(result)

    def cmd_read(self, gcmd):
        result = self.read()
        if result["status"] == "ok":
            gcmd.respond_info("Cartographer I2C 0x19 WHO_AM_I=0x%02X" % result["who_am_i"])
        else:
            gcmd.respond_info("Cartographer ID inconclusive: %s" % result.get("bus", result["status"]))


def load_config(config):
    return CartoChipId(config)
