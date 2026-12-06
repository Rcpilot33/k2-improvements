import unittest

from configure import configure


THERM = "[thermistor R3men_bed]\n"
PRO = THERM + "temperature1: 25\nresistance1: 100000\nbeta: 4157.62\n"
PLUS = (THERM + "temperature1: 25\nresistance1: 100000\ntemperature2: 97\n"
        "resistance2: 1385\ntemperature3: 248\nresistance3: 165\n")
BED = ("[heater_bed] # stock pins\nheater_pin: PC8\nsensor_pin: PC4\n"
       "sensor_type: stock  # installed sensor\nmin_temp: -30\nmax_temp: 135\n")
SAVED = "\n#*# <---------------------- SAVE_CONFIG ---------------------->\n#*# [heater_bed]\n#*# pid_kp = 42\n"


class BedProfiles(unittest.TestCase):
    def test_pro_changes_only_profile_and_sensor(self):
        for power in ("", "max_power: 0.72\n"):
            with self.subTest(power=power):
                original = "# [heater_bed]\n[extruder]\nsensor_type: stock\n" + BED + power + SAVED
                expected = original.replace(BED, PRO + "\n" + BED.replace("stock  #", "R3men_bed  #"))
                self.assertEqual(configure(original, "F012"), expected)
                self.assertEqual(configure(expected, "F012"), expected)

    def test_pro_repairs_existing_plus_profile_and_preserves_power(self):
        bed = BED.replace("stock  #", "R3men_bed  #") + "max_power: 0.8\n"
        original = PLUS + "\n" + bed + SAVED
        expected = PRO + "\n" + bed + SAVED
        self.assertEqual(configure(original, "F012"), expected)
        self.assertEqual(configure(expected, "F012"), expected)

    def test_pro_orders_an_existing_late_thermistor_before_heater(self):
        result = configure(BED + PLUS + SAVED, "F012")
        self.assertTrue(result.startswith(PRO + "\n[heater_bed]"))
        self.assertEqual(result.count(THERM), 1)
        self.assertTrue(result.endswith(SAVED))

    def test_plus_retains_table_power_and_previous_sensor_comment(self):
        for power in ("", "max_power: 1.0\n"):
            result = configure(BED + power + SAVED, "F008")
            self.assertIn(PLUS, result)
            self.assertIn("# sensor_type: stock", result)
            self.assertIn("max_power: 0.8\n", result)
            self.assertNotIn("beta:", result)
            self.assertEqual(configure(result, "F008"), result)

    def test_missing_bed_or_unknown_model(self):
        with self.assertRaises(ValueError):
            configure("# [heater_bed]\n" + SAVED, "F012")
        with self.assertRaises(ValueError):
            configure(BED, "unknown")
