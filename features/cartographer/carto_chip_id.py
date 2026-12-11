"""Identify the Cartographer accelerometer with a single WHO_AM_I read."""


class CartoChipId:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.mcu = self.printer.lookup_object("mcu cartographer", None)
        self.transfer = None
        self.reading = False
        if self.mcu is not None:
            self.mcu.register_config_callback(self.build_config)
        self.printer.lookup_object("webhooks").register_endpoint(
            "carto_chip_id/read", self.handle_read)
        self.printer.lookup_object("gcode").register_command(
            "CARTO_CHIP_ID", self.cmd_read, desc="Read the Cartographer accelerometer ID")

    def build_config(self):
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
        self.reading = True
        try:
            result = transfer.send([self.oid, [0x0f], 1])
        except self.printer.command_error:
            return {"status": "read failed"}
        finally:
            self.reading = False
        if transfer is not self.transfer or self.mcu.get_status().get("non_critical_disconnected"):
            return {"status": "unavailable"}
        status = result["i2c_bus_status"]
        data = bytearray(result["response"])
        if status not in ("SUCCESS", 0) or len(data) != 1:
            return {"status": "inconclusive", "bus": status, "bytes": len(data)}
        return {"status": "ok", "who_am_i": data[0]}

    def handle_read(self, request):
        request.send(self.read())

    def cmd_read(self, gcmd):
        result = self.read()
        if result["status"] == "ok":
            gcmd.respond_info("Cartographer I2C 0x19 WHO_AM_I=0x%02X" % result["who_am_i"])
        else:
            gcmd.respond_info("Cartographer ID inconclusive: %s" % result.get("bus", result["status"]))


def load_config(config):
    return CartoChipId(config)
