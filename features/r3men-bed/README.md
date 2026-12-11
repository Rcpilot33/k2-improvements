# R3MEN bed thermistor profile

Use this optional feature with the matching R3MEN graphite replacement bed on a K2 Pro or K2 Plus. The installer reads the printer model before selecting the thermistor profile.

## What this feature changes
This feature edits:
/mnt/UDISK/printer_data/config/printer.cfg

### K2 Pro (F012)

The Pro profile places the following section above `[heater_bed]` and sets the bed's `sensor_type` to `R3men_bed`.

```ini
[thermistor R3men_bed]
temperature1: 25
resistance1: 100000
beta: 4157.62
```

Updating an existing Pro install replaces the old three-point calibration. The installer preserves the bed pins, temperature limits, PID tuning and current power setting. If an earlier installation wrote `max_power: 0.8`, that limit stays in place.

### K2 Plus (F008)

The Plus uses the following three-point thermistor table:
```ini
[thermistor R3men_bed]
temperature1: 25
resistance1: 100000
temperature2: 97
resistance2: 1385
temperature3: 248
resistance3: 165
```

It updates the `[heater_bed]` section:
```ini
sensor_type: R3men_bed
# sensor_type: EPCOS 100K B57560G104F
max_power: 0.8
```

`max_power: 0.8` limits bed heater output. This is mainly for 110V users, where the lower voltage can require higher current draw. 220V users may not need this limit and can tune/remove it if appropriate for their setup.

## Backup
Before making changes, the installer creates a timestamped backup:
/mnt/UDISK/printer_data/config/printer.cfg.r3men-bed.YYYYMMDD-HHMMSS.bak

## After install
Run:
```gcode
FIRMWARE_RESTART
```

Do not run `SAVE_CONFIG` before restarting Klipper. The installer edits `printer.cfg` directly; `FIRMWARE_RESTART` is needed so Klipper reloads the updated bed heater configuration.

Before heating the bed, confirm that the bed temperature reading is reasonable at room temperature.

## Recommended validation
After `FIRMWARE_RESTART`, confirm the bed temperature still reads normally.

Low-temperature heat test:
```gcode
SET_HEATER_TEMPERATURE HEATER=heater_bed TARGET=40
```

If the bed temperature rises normally and stabilizes, run bed PID calibration before normal printing.

If your printer has the Creality `BEDPID` macro, run:
```gcode
BEDPID
```

Otherwise run:
```gcode
PID_CALIBRATE HEATER=heater_bed TARGET=100
SAVE_CONFIG
```

After Klipper restarts, test the bed at your normal operating temperature before starting a print.
