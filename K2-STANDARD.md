# Creality K2 Standard setup

The 260 mm **Creality K2 (F021)** uses the same SSH command as the K2 Pro and K2 Plus.
The installer detects the model and opens **K2 INSTALLER** for the Standard.
Keep a working backup of the printer configuration and the original K2 slicer profile.
Use firmware intended for the exact printer. This guide does not cover the K2 SE.

## Install over SSH

With the printer idle, run `get_sn_mac.sh model`. Continue only if it prints `F021`.
On releases other than `1.1.5.5` and `1.1.8.3`, also check that `get_sn_mac.sh board` prints
`CR0CN200400C10` and `get_sn_mac.sh structure_version` prints `0`.
Structures 1 and 2 use different factory profiles. The installer blocks setup
and repairs if it cannot verify the base profile on these releases.

For a fresh install or to switch from `integration-testing` or `K2-standard-support`
to `main`, run the following as root. If already installed, back up first and
exit the old menu. If an OTA already ran, keep your pre-OTA backup.

```sh
python3 -c 'import urllib.request; urllib.request.urlretrieve("https://raw.githubusercontent.com/Rcpilot33/k2-improvements/main/bootstrap.sh", "/tmp/bootstrap.sh")' && sh /tmp/bootstrap.sh --menu
```

Enter `y` to open the menu. Confirm **K2 INSTALLER** and **main** at the top.
If you already have K2 Improvements, go directly to **6. Update installer / apply updates**.
The command switches the installer branch without repeating printer setup.
Later updates follow the branch shown in the menu.

Record the firmware, branch, commit and Status and diagnostics screen. If the menu
does not reopen after SSH reconnects, run `cd /mnt/UDISK/root/k2-improvements && sh menu.sh`.

## Stock probe setup

1. Select **2. Install or change setup → 1. Install stock probe / no-Cartographer setup**.
   Leave optional extras off. Wait until the protected restart succeeds and the motor
   controller reports ready. If it fails, stop and save the logs before trying motion.
2. Check the stock thermistor, bed and nozzle readings and make sure the build plate
   is correctly seated. The chamber has ventilation only. START_PRINT uses a 35 °C
   fan target, ignores slicer chamber heat and uses a 0.0 °C chamber mesh key.
   M191 delegates to the factory M141 fan control without a heating wait.
3. With clearance and the emergency stop accessible, supervise XY homing, then full
   homing. Verify central Z homing. Stop on unexpected motion, contact or a probe
   error. `SCREWS_TILT_CALCULATE` uses the physical screw centers in millimeters,
   starting at front left (12, 50), then front right (247, 50),
   rear right (247, 215) and rear left (12, 215). Verify probe placement and
   the CW-M4 thread setting before using the adjustment results.
   If Bed Assist is available, use **STC Bed Drop** to change the 200 mm
   drop after probing. Otherwise edit `bed_drop_distance` under `[screws_tilt_adjust]`
   in `custom/overrides.cfg`, then restart while idle. Set it to `0` to skip
   the drop. See [Screws Tilt Adjust](features/screws_tilt_adjust/README.md).
4. Make and save a new default mesh, wait for the protected restart, and check
   homing again. Use the [K2 Standard templates](installer/extras/kamp-adaptive-purge/slicer-templates/k2-standard/)
   in a **Creality K2 0.4 mm** preset. Start with the material-only file for your
   slicer and a small centered single-material cube. In OrcaSlicer, also replace
   **Change filament G-code** with the [Standard Y140 template](installer/extras/kamp-adaptive-purge/slicer-templates/k2-standard/orca-change-filament.gcode).
   Reslice and supervise the first layer.
5. Power-cycle while idle. Repeat homing and the same print from cold to check that
   the probe and saved setup survive a reboot. Save the installer log and klippy.log
   from `/mnt/UDISK/printer_data/logs/` if anything fails. Include which step failed.

## Experimental bed-only chamber warmup

On the `k2-standard-adaptive-mesh` branch, this trial is limited to stock
PR Touch on F021 firmware `1.1.8.3`, board `CR0CN200400C10`, structure `0`.
Physical testing is pending. Run **Update installer / apply updates** while idle.
Refresh Fluidd and open **Bed Settings → Bed Assist**.

- **Machine Heat Soak**, **Mesh Heat Soak** and **STC Bed Drop** work with
  warmup disabled. Times are in minutes. Adaptive PR Touch uses the longer
  soak once unless the slicer specifies `SOAK_TIME`.
- Warmup starts disabled. Set **Bed-only Chamber Target** and enable
  **Bed Assist** to try it during the next stock `START_PRINT`. Either a
  zero target or disabling Bed Assist skips it. Settings persist between jobs.
  Saving the dialog does not move the bed or turn on heat.
- For a first supervised test, set **Fixed Bed Target** to the intended
  print bed temperature, **Bed Target Increase** to zero and choose a
  chamber goal above the measured temperature plus **Assist Trigger Delta**.
  This tests circulation without boosting bed heat. Check clearance at
  **Bed Z Height** and **Bed Return Z Height**. Use temperatures appropriate
  for the filament and build surface. The trial limits the chamber goal to
  40 °C and bed heating to the [K2 rated maximum of 100 °C](https://cdn.creality.com/ow/official/6bbb36e0-25b7-42b9-bb91-0451320ba2b0.pdf#page=9).
- Once homed and at print bed temperature, the printer moves to the assist
  height and cycles the model and side fans. A positive increase overrides
  the fixed bed target. The temporary exhaust target is the chamber goal
  plus **Chamber Fan Margin**, capped at 45 °C. **Chamber Wait Maximum Delta**
  limits overshoot. There is no active chamber heater.
- At the goal or after 15 minutes, the printer restores the original bed
  and exhaust targets, returns to the configured Z height and waits for the
  bed to settle within **Bed Restore Tolerance**. The return side fan runs
  when the bed target was raised. A second 15-minute timeout stops startup
  if the bed has not settled. Watch the first run and verify temperatures
  before probing. Cancel ends the warmup without a return move.

The trial leaves factory `M141`, fan-only `M191`, slicer templates and the
`0.0c` chamber mesh key unchanged.

## Experimental PR Touch adaptive mesh

The `k2-standard-adaptive-mesh` test branch supports stock PR Touch on F021
firmware `1.1.8.3`, board `CR0CN200400C10`, structure `0`. The stock module
versions match RC4. Physical testing is pending.

1. Back up the configuration and check the branch in the menu. On an existing
   installation, run **Update installer / apply updates**. Keep the stock setup.
2. Check the saved full-bed `default` grid against the active `probe_count`.
   For example, a 19×19 configuration requires a 19×19 default. If they differ,
   supervise **Home All** and **Calibrate** in Fluidd, save as `default`, then
   **Save Config & Restart**. Wait for Klipper to return to Ready. Skip Z tilt
   on this single-Z model.
3. While idle, select **Optional extras → Adaptive mesh every print (PR Touch)**.
   After the protected restart, refresh Fluidd and check **PR Touch Mesh → Status**.
4. Supervise a small centered print. Check that probing covers the first layer
   and KAMP purge before extrusion. Verify the original full-bed profile remains
   intact. Select **Saved** between jobs to return to saved meshes.

See the [adaptive mesh guide](installer/extras/prtouch-adaptive-mesh/README.md)
for fallback behavior and mode controls.

## Cartographer setup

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

Use **Update installer / apply updates** for later revisions on `main`.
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
   Confirm the update and let the menu reload on `main`.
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
