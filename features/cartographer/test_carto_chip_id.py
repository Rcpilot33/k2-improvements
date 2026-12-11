"""Exercise the RC3 chip-ID responses without USB or a running printer."""
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

from features.cartographer.carto_chip_id import CartoChipId


class ChipIdTests(unittest.TestCase):
    def setUp(self):
        self.printer = Mock()
        self.printer.command_error = ValueError
        self.printer.get_state_message.return_value = ("Ready", "ready")
        self.mcu, pins, self.stats = Mock(), Mock(), Mock()
        self.objects = {"mcu cartographer": self.mcu, "pins": pins, "print_stats": self.stats,
                        "gcode": Mock(), "webhooks": Mock()}
        self.printer.lookup_object.side_effect = self.objects.get
        config = Mock()
        config.get_printer.return_value = self.printer
        pins.get_pin_resolver.return_value.reserved = {}
        pins.active_pins = {}
        pins.lookup_pin.side_effect = lambda name, share_type: {"pin": name.split(":")[1]}
        self.mcu.get_constants.return_value = {"MCU": "stm32g431xx"}
        self.mcu.get_status.return_value = {"mcu_version": "CARTOGRAPHER v4 6.2.0"}
        self.mcu.create_oid.return_value = 7
        self.mcu.seconds_to_clock.return_value = 850
        self.stats.get_status.return_value = {"state": "standby"}
        self.chip = CartoChipId(config)
        self.chip.build_config()
        self.query = self.mcu.lookup_query_command.return_value

    def test_rc3_responses_are_read_fresh(self):
        self.assertEqual(self.mcu.add_config_cmd.call_args.args[0],
                         "i2c_set_sw_bus oid=7 scl_pin=PA13 sda_pin=PA14 pulse_ticks=850 address=25")
        self.query.send.side_effect = [
            {"i2c_bus_status": "SUCCESS", "response": b"D"},
            {"i2c_bus_status": "START_NACK", "response": b"D"},
            {"i2c_bus_status": "SUCCESS", "response": b""},
        ]
        self.assertEqual(self.chip.read(), {"status": "ok", "who_am_i": 0x44})
        self.assertEqual(self.chip.read()["bus"], "START_NACK")
        self.assertEqual(self.chip.read()["status"], "inconclusive")
        self.query.send.assert_called_with([7, [15], 1])

    def test_inactive_disconnected_and_busy_skip_read(self):
        for state in ("printing", "paused"):
            self.stats.get_status.return_value = {"state": state}
            self.assertEqual(self.chip.read()["status"], "busy")
        self.mcu.get_status.return_value["non_critical_disconnected"] = True
        self.assertEqual(self.chip.read()["status"], "unavailable")
        self.mcu.get_constants.return_value = {"MCU": "stm32f042x6"}
        self.mcu.create_oid.reset_mock()
        self.chip.build_config()
        self.mcu.create_oid.assert_not_called()
        self.query.send.assert_not_called()

    def test_read_error_allows_retry(self):
        self.query.send.side_effect = [ValueError("timeout"), {"i2c_bus_status": 0, "response": b"D"}]
        self.assertEqual(self.chip.read()["status"], "read failed")
        self.assertEqual(self.chip.read()["who_am_i"], 0x44)

    def test_read_runtime_variant_from_each_bundled_binary(self):
        images = Path(__file__).parent / "firmware/firmware"
        self.mcu.get_status.return_value["mcu_version"] = "CARTOGRAPHER 6.3.0"
        for variant in ("full", "lite"):
            data = (images / f"CartographerV4_6.3.0_USB_{variant}_8kib_offset.bin").read_bytes()
            def read_word(params):
                order, address = params
                self.assertEqual(order, 2)
                offset = address - 0x08002000
                self.assertIn(offset, (0x4DB8, 0x4DBC))
                return {"val": int.from_bytes(data[offset:offset + 4], "little")}
            self.query.send.side_effect = read_word
            self.assertEqual(self.chip.firmware_variant(), variant.title())
        self.query.send.side_effect = [{"val": 0}, {"val": 0}]
        self.assertIsNone(self.chip.firmware_variant())

    def test_variant_read_skips_unsupported_firmware_busy_and_disconnected(self):
        self.assertIsNone(self.chip.firmware_variant())
        self.mcu.get_status.return_value["mcu_version"] = "CARTOGRAPHER 6.3.0"
        self.stats.get_status.return_value["state"] = "printing"
        self.assertIsNone(self.chip.firmware_variant())
        self.stats.get_status.return_value["state"] = "standby"
        self.mcu.get_status.return_value["non_critical_disconnected"] = True
        self.assertIsNone(self.chip.firmware_variant())
        self.query.send.assert_not_called()

    def test_630_uses_the_named_hardware_bus(self):
        pins = self.objects["pins"]
        pins.active_pins = {}
        self.mcu.get_status.return_value = {"mcu_version": "CARTOGRAPHER 6.3.0"}
        self.mcu.get_enumerations.return_value = {"i2c_bus": {"i2c1_PA13_PA14": 1}}
        bus = Mock()
        with patch("features.cartographer.bus", bus, create=True):
            self.chip.build_config()
        bus.resolve_bus_name.assert_called_once_with(self.mcu, "i2c_bus", "i2c1_PA13_PA14")
        self.assertEqual(self.mcu.add_config_cmd.call_args.args[0],
                         "i2c_set_bus oid=7 i2c_bus=i2c1_PA13_PA14 rate=100000 address=25")

    def test_ready_readings_survive_print_and_pause_until_disconnect(self):
        self.mcu.get_status.return_value["mcu_version"] = "CARTOGRAPHER 6.3.0"
        self.query.send.side_effect = [
            {"i2c_bus_status": 0, "response": b"D"}, {"val": 0x23A6F503}, {"val": 0x33202001}]
        self.chip.schedule_refresh()
        callback = self.printer.get_reactor.return_value.register_callback.call_args.args[0]
        callback(0.)
        self.query.send.reset_mock()
        request = Mock()
        for state in ("printing", "paused"):
            self.stats.get_status.return_value["state"] = state
            self.chip.handle_read(request)
            request.send.assert_called_with({"status": "busy", "last_known_who_am_i": 68})
            self.chip.handle_firmware(request)
            request.send.assert_called_with({"variant": "Full"})
        self.chip.clear_status()
        self.chip.handle_read(request)
        request.send.assert_called_with({"status": "busy", "last_known_who_am_i": None})
        self.assertIsNone(self.chip.firmware_variant())
        self.query.send.assert_not_called()

    def test_failed_read_exposes_last_id_only_as_display_metadata(self):
        self.query.send.side_effect = [{"i2c_bus_status": 0, "response": b"D"}, ValueError("timeout")]
        self.chip.read()
        request = Mock()
        self.chip.handle_read(request)
        request.send.assert_called_with({"status": "read failed", "last_known_who_am_i": 68})
        self.chip.build_config()
        self.assertEqual(self.chip.last_known, {})

    def test_superseded_read_cannot_identify_replacement_board(self):
        def swap(params):
            self.chip.clear_status()
            return {"i2c_bus_status": 0, "response": b"D"}
        self.query.send.side_effect = swap
        self.assertEqual(self.chip.read(), {"status": "unavailable"})
        self.assertEqual(self.chip.last_known, {})
