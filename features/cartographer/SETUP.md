# K2 Cartographer Setup

## Firmware

Use the full firmware by default; it has been tested to work well with the new Cartographer plugin and the new USB bridge.

It runs at 2x the sampling rate of K1/lite, so it is generally the better option.

K1/lite is still available as a fallback if you see timing issues (for example TRSYNC errors/timeouts), or if you just want a more conservative setup.

The installer changes the untouched stock `probe_count: 19,19` to
`probe_count: 50,50` and writes `speed: 150` under `[bed_mesh]` in the durable
`custom/overrides.cfg`. These defaults were validated with the supported V3
and V4 firmware. Full-firmware users may explicitly raise the speed to `200`
when they prefer faster scans and have verified adequate sample coverage.
The 50 by 50 grid places mesh points closer together than a 31 by 31 grid.
On Lite firmware, samples along the scan path are about 0.63 mm apart at
150 mm/s. For the roughly 0.45 mm spacing target from mesh tuning, consider
setting `speed: 100` in the same section. At that speed, Lite samples about
every 0.42 mm. Updates preserve a customized probe count or speed.
The same Cartographer-only override selects one spiral run by default, avoiding
the direction-aligned ridges observed with snake scanning on K2 installations.
Cartographer settings are grouped in `overrides.cfg` with the other settings a
user may tune; reinstalling or updating preserves existing values.

Flashing instructions are available [here](./firmware/README.md).

## Recommended K2 menu workflow

1. Install Cartographer through **Install or change setup -> Cartographer
   setup**, or use **Convert stock setup to Cartographer** when the supported
   stock-probe path is already installed.
2. Select the mount profile matching the physical mount. The default
   Stranula mount has been used for successful prints on both the Plus and Pro.
   Both final JimmyV presets passed hardware testing on the K2 Plus.
   The original JimmyV legacy mount remains untested.
3. Confirm the installer's protected Klippy-code reload, firmware-reset
   recovery, and K2 initialization wait completed successfully. If it did not,
   fully power-cycle the printer before the next `G28`.
4. With the build plate fitted and clearance for XY travel, check probe
   communication with `CARTOGRAPHER_QUERY`, then home XY with `G28 X Y`.
   On a first installation, select the default profile and run
   `A21_CARTO_SCAN_SELECTED` for manual Scan calibration before homing Z.
5. With the Scan model loaded, home Z. On the dual-Z Plus, run
   `Z_TILT_ADJUST` and re-home Z. The Pro has one Z drive.
   Complete Touch calibration and run `SAVE_CONFIG`.
6. Wait for the protected `SAVE_CONFIG` firmware restart to finish. Power-cycle
   before homing only if the restart reports an error.
7. [Update your slicer's machine start G-code](../../INSTALL.md#update-your-slicers-machine-start-g-code)
   and reslice the test print so `START_PRINT` receives the chamber temperature
   and filament type.
8. Tune final Z with an actual first-layer print. Touch calibration establishes
   the model threshold and speed; it does not replace print-level Z tuning.
9. The default selector and shared calibration actions are installed with
   Cartographer. Optionally enable **Cartographer plate workflow** to reveal
   selectors for separate `textured_pei`, `epoxy`, `high_temp`, and `custom`
   model pairs and add automatic slicer selection.

### First setup on a K2 Pro with the Stranula mount

1. After conversion and the protected restart, inspect the **loaded**
   configuration. For the 5.8 mm spacers, Y endstop and minimum should both
   be `-0.7`. Check probe offset `0,-15`, mesh bounds `10,5` to `290,280`
   and zero reference `150,150` before moving the toolhead.
2. Check the probe, XY home, Scan calibration and centered Z home one at a
   time as above. Verify door clearance on Y home and the nozzle position
   at the reference. Complete Touch calibration and the protected restart.
3. Load the calibrated model pair, home and scan the bed. Check the mesh
   in Fluidd before starting the first small print. During print preparation
   verify the adaptive mesh, selected final Z mode and return from the rear
   purge area to Y300.

## Print the Cartographer mount for K2

Stranula designed the default Cartographer mount and hosts the
[mount, shroud and spacers](https://www.printables.com/model/1198696-k2-plus-cartographer-mount-shroud-and-spacers) on Printables.
Use the 5.8 mm Y-homing spacers with the Stranula mount. JimmyV mounts use no
Y-homing spacers.

We recommend printing these at a minimum in PETG, but ABS, ASA or any other high glass transition temp filament is preferred.

The files are provided in the desired printing orientation, use a setting that you are comfortable with for functional parts with reasonable tolerances

## Current installation options for routing the carto USB cable:

Option 1. use a top glass riser like this from [Stranula](https://www.printables.com/model/1093082-k2-plus-cfs-riser-ventilation-and-storage)

Option 2. Route the cable through the gasket in the back of the machine where the PTFE tube exits:

  Step 1: Remove the circled ptfe clip from the back of the machine and disconnect the the ptfe tube going inside the machine.

  ![image](https://github.com/user-attachments/assets/d4c46722-546d-46ac-a046-1106c9abd11c)

  Step 2: Pull the PTFE tube and the rubber gasket from inside the k2 chamber.

 ![image](https://github.com/user-attachments/assets/eff4dc8f-c873-4c33-a054-5e4368c0f09f)

 ![image](https://github.com/user-attachments/assets/2259ba4b-8122-4bf1-89c8-61adad2841f7)

 Step 3: Run the Carto USB cable JST connector from outside of the back of the machine to inside.

 Step 4: Either shove the gasket back in place as best you can or cut a small piece from the bottom left corner of the gasket (facing the back of the machine) to accomodate the cable.

 Step 5: Secure the USB cable to the hotend cable chain with either zip ties or cable chain hooks and ensure enough slack for full movement of the toolhead without and tugging and rubbing on the USB cable.

 Step 6: plug the USB end of the cable into the external usb port and secure to the outside.

 ![image](https://github.com/user-attachments/assets/9e3648f0-b428-4a4d-b647-1a996f420530)

 ![image](https://github.com/user-attachments/assets/3b00fb9d-981c-4f1a-8497-1a4a6e8cef47)

## Calibration details

Follow steps 1-6 in the [scan calibration guide](https://docs.cartographer3d.com/cartographer-probe/installation-and-setup/software-configuration/scan-calibration), then complete steps 1-4 in the [touch calibration guide](https://docs.cartographer3d.com/cartographer-probe/installation-and-setup/software-configuration/touch-calibration).

Use `A11` and the shared actions below for the default plate. If the optional
Cartographer plate workflow is installed, its named selectors use the same
actions for each physical plate:

1. Select `default`, `textured_pei`, `epoxy`, `high_temp`, or `custom` with
   `A11` through `A15`.
2. Run `A21_CARTO_SCAN_SELECTED`.
3. Run `A22_CARTO_TOUCH_SELECTED`.
4. Run `SAVE_CONFIG`.
5. After the protected firmware restart completes, select the profile again
   and run `A23_CARTO_LOAD_SELECTED`.

Selection by itself does not load a model. Full button names, fallback
behavior, and validation results are in the
[Cartographer macro guide](../../installer/extras/cartographer-macros/README.md).

Touch calibration chooses and verifies the model's detection threshold and
speed. Its initial `z_offset` is not the final print-tuned Z height. Complete a
first-layer print, adjust live Z as needed, and save that result to establish
the final print Z for the selected Touch model.
