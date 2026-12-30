# Creality K2 Standard hardware test

These steps cover the 260 mm **K2 Standard (F021)** on `integration-testing`. Physical validation is pending.
Keep a working backup of the printer configuration and the original K2 slicer profile.
Use firmware intended for the exact printer. The K2 SE is outside this test.

## Install over SSH

With the printer idle, run `get_sn_mac.sh model`. Continue only if it prints `F021`.
On releases other than `1.1.5.5` and `1.1.8.3`, also check that `get_sn_mac.sh board` prints
`CR0CN200400C10` and `get_sn_mac.sh structure_version` prints `0`.
Structures 1 and 2 use different factory profiles. The installer blocks setup
and repairs if it cannot verify the base profile on these releases.

For a fresh installation or to switch from `K2-standard-support`, run the
following as root. The updater follows your current branch, so switching
requires this one-time bootstrap. If already installed, back up first and
exit the old menu. If an OTA already ran, keep your pre-OTA backup.
The bootstrap refreshes the installer checkout and opens the menu. Existing
users can go directly to **6. Update installer / apply updates**.

```sh
python3 -c 'import urllib.request; urllib.request.urlretrieve("https://raw.githubusercontent.com/Rcpilot33/k2-improvements/integration-testing/bootstrap.sh", "/tmp/bootstrap.sh")' && sh /tmp/bootstrap.sh --branch integration-testing --menu
```

Confirm **K2 STANDARD INSTALLER (F021)** and **integration-testing** at the top.
Record the firmware, branch, commit and Status and diagnostics screen. If the menu
does not reopen after SSH reconnects, run `cd /mnt/UDISK/root/k2-improvements && sh menu.sh`.

## First test with the original probe

1. Select **2. Install or change setup → 1. Install stock probe / no-Cartographer setup**.
   Leave optional extras off. Wait until the protected restart succeeds and the motor
   controller reports ready. If it fails, stop and save the logs before trying motion.
2. Check the stock thermistor, bed and nozzle readings and make sure the build plate
   is correctly seated. The chamber has ventilation only. START_PRINT uses a 35 °C
   fan target, ignores slicer chamber heat and uses a 0.0 °C chamber mesh key.
   M191 delegates to the factory M141 fan control without a heating wait.
3. With clearance and the emergency stop accessible, supervise XY homing, then full
   homing. Verify central Z homing. Stop on unexpected motion, contact or a probe
   error. `SCREWS_TILT_CALCULATE` uses Mitch's measured screw centers rounded to
   millimeters, starting at front left (17, 49), then front right (248, 49),
   rear right (248, 219) and rear left (17, 219). Verify probe placement and
   the CW-M4 thread setting before using the adjustment results.
4. Make and save a new default mesh, wait for the protected restart, and check
   homing again. Use the [K2 Standard templates](installer/extras/kamp-adaptive-purge/slicer-templates/k2-standard/)
   in a **Creality K2 0.4 mm** preset. Start with the material-only file for your
   slicer and a small centered single-material cube. In OrcaSlicer, also replace
   **Change filament G-code** with the [Standard Y140 template](installer/extras/kamp-adaptive-purge/slicer-templates/k2-standard/orca-change-filament.gcode).
   Reslice and supervise the first layer.
5. Power-cycle while idle. Repeat homing and the same print from cold to check that
   the probe and saved setup survive a reboot. Save the installer log and klippy.log
   from `/mnt/UDISK/printer_data/logs/` if anything fails. Include which step failed.

## Cartographer testing

Use **2 → 2** only with Cartographer fitted. Use a powered USB connection.
The K2 Standard has no factory nozzle camera. The camera rail modification and
R3MEN bed profile are unavailable. Keep user settings in `custom/overrides.cfg`.
Follow the menu's calibration checklist and verify the active configuration before motion.

| Mount | Probe offset Y | Mesh min | Mesh max | Y endstop and minimum |
|---|---:|---|---|---|
| Stranula with 5.8 mm spacers | −15 | 10,5 | 250,240 | +2.8 |
| JimmyV legacy | +36 | 5,36 | 255,250 | Stock |
| JimmyV final without 3DO | +12 | 5,12 | 255,250 | Stock |
| JimmyV final with 3DO | +17 | 5,17 | 255,250 | Stock |

All presets assume X offset 0 and a 130,130 reference. These limits need physical
validation. The Stranula Y minimum is calculated from the factory −3 mm endstop
plus 5.8 mm spacers. Confirm spacer thickness and keep **all** nozzle paths at
Y ≥ 2.8 mm with that mount, including brims and startup moves. The fixed purge
uses Y2.8 for Stranula and Y0 for JimmyV and the stock probe. Check probe,
brush, chute and cable clearances. Verify the live probe and calibrate Scan before
Z homing, then calibrate Touch and mesh. Repeat the cold-start check.

## Updates

Stay on `integration-testing`. Use **Update installer / apply updates** for later revisions.
For the fixed purge, apply the **Macros** update before using the new
[Standard start templates](installer/extras/kamp-adaptive-purge/slicer-templates/README.md#k2-standard-f021).
Replace the machine start block in saved slicer presets and reslice. Earlier
fixed-purge exports keep their original coordinates. KAMP presets still use `LINE_PURGE`.

### Recover after an OTA to 1.1.8.9 or 1.1.8.16

Both releases have been checked offline for the original Standard hardware
above. You can follow the same steps with either probe on later firmware.
OTA review lets you decide whether to proceed on an untested release.

1. Before the OTA, use **6 → 5** to save the setup. If the OTA already ran,
   keep your existing backups and skip this step.
2. With the printer idle, choose **6 → 3, Update installer files only**.
   Confirm the update and let the menu reload on `integration-testing`.
3. Choose **6 → 1, Review installed setup and firmware change**. Check the
   probe setup, settings differences and proposed repairs. If you already
   restored settings, continue the same review. Let the installer handle
   the protected restart.
4. Wait for the installer to verify the setup on the new firmware before
   homing or printing. If verification fails, keep the backup and save
   `/mnt/UDISK/printer_data/logs/k2-installer.log`. After addressing the
   failure, retry **6 → 1**.

### Cancel from Fluidd

With a positive Y minimum, Creality's Fast Stop recovery can try to reach X0 Y0
when a print has a coordinate offset. On the Standard, the managed Fast Stop
helper now resets the coordinate origin in place before the factory heater
shutdown and `END_PRINT`. The factory end routine can still lift and park.
Profiles that can reach Y0 keep the original recovery.

Fresh installations include this change. On existing installations, apply
**START_PRINT Fast Stop** from **Update installer / apply updates** and wait
for the protected restart. The cancel fix needs no slicer change. Verify
`K2 Standard: in-place cancel recovery enabled` in `klippy.log` on a positive-Y
setup. During a supervised small print, cancel from Fluidd and check for
heater targets at zero, normal end-of-print cleanup and no `key586` error.
Keep the configured Y minimum and spacers in place.

### Other updates

The Standard migrations refresh installed single-Z macros, screw points and the
managed Cartographer baseline where present. Check custom offsets, mesh limits and
calibration after an upgrade. Existing user overrides take precedence. A manually
modified third-party installation with embedded probe sections needs review before
conversion. Do not copy a Plus or Pro printer.cfg or reuse its sliced files.
