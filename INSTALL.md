# Complete Installation and Recovery Guide

For a first installation, [back up the printer](#before-installation),
[run the bootstrap for your model](#bootstrap), then [choose your probe setup](#choose-the-setup-path).
Before printing, [update your slicer's machine start G-code](#update-your-slicers-machine-start-g-code),
then follow the instructions for [stock PR Touch](#stock-pr-touch-first-print-preparation)
or [Cartographer calibration](#cartographer-mount-offsets-and-calibration).

Already running K2 Improvements? Go directly to [optional extras](#optional-extras),
[installer updates](#updating), or [firmware OTA backup and recovery](#recover-after-a-firmware-ota).

> [!IMPORTANT]
> **Creality K2 (F021), K2 Pro (F012), and K2 Plus (F008)** use the same install command.
> The installer detects the model. For the 260 mm K2, review the
> [K2 Standard hardware checks and setup steps](./K2-STANDARD.md).

## Safety and compatibility

> [!WARNING]
> These scripts modify the printer's rooted operating system, Klipper,
> Moonraker, Fluidd, firmware-facing services, and printer configuration. Use
> them entirely at your own risk and back up anything you want to preserve.
> The maintainers and contributors accept no responsibility or liability for
> printer or probe damage, data loss, failed prints, personal injury, fire, or
> any other loss resulting from installation or use.

> [!CAUTION]
> Do not use Klipper's host-only `RESTART` command or
> `/etc/init.d/klipper restart` by itself before homing. Configuration-only
> changes and protected `SAVE_CONFIG` use `FIRMWARE_RESTART`. Installers that
> replace loaded Klippy Python modules use a guarded host restart followed by
> firmware-reset recovery and the K2 initialization wait. If a protected
> sequence reports an error, power-cycle before running `G28`.

The modifications are not compatible with Creality Print's **Print
Calibration** option or Creality's automatic print-calibration workflow.
Complete the factory setup before installing, leave **Print Calibration**
disabled when sending prints, then use the provided manual calibration,
bed-mesh, and tuning workflows.

Use firmware built for your printer model. The Plus and Pro both have a
`1.1.5.5` release. In the OTA image, `sw-description` gives the firmware version.
Inside `rootfs`, `DISTRIB_TARGET` in `/etc/openwrt_release` identifies the board as
`CR0CN240110C10` for the Plus or `CR0CN200400C10` for the K2 Standard and Pro.

On the K2 Plus, the installer is expected to work from `1.1.3.13` through
`1.1.8.0`, inclusive. For a new Plus installation, choose `1.1.5.2` or later
within the range for the stock firmware fixes introduced in `1.1.5.2`.

Both setup paths and OTA review warn about
firmware outside the [documented coverage](./README.md#validated-firmware).
You can proceed with the usual confirmation. An offline review means physical
testing is pending. If the installed version is unknown, verification cannot
save a new baseline. Keep the previous backup until verification succeeds. Model, hardware profile and
component checks still apply. See the
[Standard recovery steps](./K2-STANDARD.md#recover-after-an-ota-to-1189-or-11816).

## Before installation

### Back up the printer

Back up the printer configuration, custom macros, saved meshes, calibration
data, and any other files you want to keep. A factory reset and some recovery
operations are destructive.

### Recommended clean starting point

For the most predictable installation, start with freshly installed firmware
or a factory-reset stock printer.

#### Multiple CFS units

> [!WARNING]
> A Creality factory reset can change CFS unit numbers even if the cables
> stay in place. For example, selecting **1A** after a reset may feed from
> the unit previously numbered **2**.
>
> Before resetting, record each physical unit's number and the spools in
> its slots. After setup, compare the touchscreen's slot assignments with
> the physical spools. Check the slicer's mapping before your first print.

If you want a particular unit to be CFS 1, you can try completing initial
setup with only that unit connected. Power off the printer before disconnecting
or reconnecting CFS cables. Verify the numbers again with all units connected.

#### Reset over SSH

Creality's standard reset can be triggered over SSH:

```sh
echo "all" | /usr/bin/nc -U /var/run/wipe.sock
```

> [!WARNING]
> This command is destructive. Do not run it until the required files are
> backed up. The SSH session is expected to disconnect while the printer
> resets. After the reset, complete the stock on-screen setup before installing
> these modifications.

The standard `wipe.sock` reset does not reliably remove every leftover
top-level directory under `/mnt/UDISK`. When replacing or recovering an
existing K2 Improvements or other third-party installation, use the menu's
**Maintenance and recovery → Factory reset and cleanup tools** instead. Its
`factory-reset-improved` workflow removes the leftover third-party and user
UDISK directories identified by its dry run and then invokes the standard
`wipe.sock` reset. It clears the Creality data tree except for the lifetime
print counter. See [Factory reset and cleanup](#factory-reset-and-cleanup)
for backup instructions.

### Complete the stock setup

After installing the firmware or completing the reset:

1. Complete the full on-screen Creality setup.
2. Run its factory calibrations, including cutter calibration and input shaping.
3. Restore the network connection.
4. Enable root access under **Settings → General → Root Account Information**.
5. Record the root password and printer IP address.
6. Connect over SSH as `root` on port `22`.
7. Make sure no print is active.

[MobaXterm](https://mobaxterm.mobatek.net/) is a convenient Windows SSH client
and includes a graphical SFTP browser.

## Bootstrap

Bootstrap installs Entware when needed, configures the larger persistent root
home, and installs the repository under:

```text
/mnt/UDISK/root/k2-improvements
```

### Install from main

Run this command over SSH on the K2, K2 Pro, or K2 Plus.

```sh
python3 -c 'import urllib.request; urllib.request.urlretrieve("https://raw.githubusercontent.com/Rcpilot33/k2-improvements/main/bootstrap.sh", "/tmp/bootstrap.sh")' && sh /tmp/bootstrap.sh --menu
```

The `--menu` path asks whether to open the installer after bootstrap. Enter
`y` to continue. A blank answer, `n`, or input failure finishes bootstrap
without opening the menu.

Check that the branch is **main**. The K2 Standard heading is **K2 INSTALLER**.
Choose **1. Status and diagnostics** to see which components are installed.
If you previously used a testing branch, running the command above once
switches the installer to `main`. Choose **6. Update installer / apply updates**
to review pending changes without repeating setup.

### Bootstrap without the menu prompt

To install from `main` and open the menu later, run:

```sh
python3 -c 'import urllib.request; urllib.request.urlretrieve("https://raw.githubusercontent.com/Rcpilot33/k2-improvements/main/bootstrap.sh", "/tmp/bootstrap.sh")' && sh /tmp/bootstrap.sh --no-menu
```

The default when no menu flag is supplied is also `--no-menu`.

### Open the menu over SSH

Reconnect after bootstrap so the shell loads the new root home and Entware
command path. From any directory, type

```sh
k2
```

Exiting the menu returns you to the same directory. The shortcut opens the
current checkout on K2 Plus, K2 Pro and K2 Standard, with either probe setup.

On an existing installation, use **Update installer / apply updates** and
apply **SSH menu command (k2)**. This action needs no restart. The installer
preserves an existing command named `k2`. You can always open the menu by
its full path, including before applying the update.

```sh
sh /mnt/UDISK/root/k2-improvements/menu.sh
```

If an HTTPS download reports that a certificate is not yet valid, verify the
printer's date, time, and timezone. Correct them from the printer screen or
synchronize the clock before retrying bootstrap.

## Prepare Cartographer hardware

Skip this section when keeping stock PR Touch.

Complete the stock Creality setup first. Then:

1. Power off the printer.
2. Install the correct Cartographer mount. The default
   [Stranula mount](https://www.printables.com/model/1198696-k2-plus-cartographer-mount-shroud-and-spacers) uses Y-homing spacers.
   JimmyV mounts use no spacers.
3. Install the wiring and USB connection.
4. Confirm whether the probe is Cartographer V3 or V4.
5. Power on, run bootstrap, and open the installer.
6. Review **Cartographer tools → Firmware flash** before installing the
   Cartographer software path. The normal flasher checks the required plugin
   before entering Katapult and offers plugin-only preparation if needed. This
   does not enable Cartographer or change the stock-probe configuration.

Use only the bundled firmware matching the connected hardware. Selecting the
wrong mount profile, omitting required spacers, or flashing firmware for the
wrong hardware can produce incorrect probe positioning or leave the probe
unavailable.

## Choose the setup path

| Goal | Menu path | Behavior |
|---|---|---|
| Keep stock PR Touch | **Install or change setup → Stock probe** | Installs the supported core stack without Cartographer. |
| Install Cartographer | **Install or change setup → Cartographer setup** | Installs Cartographer and offers the required mount-offset picker. |
| Convert an installed stock setup | **Install or change setup → Convert stock setup to Cartographer** | Retains and skips compatible components already installed by the stock path. |
| Return to the original probe | [Install or change setup → Return to stock PR Touch](#return-to-stock-pr-touch) | Experimental, K2 Plus stock or dual-slot custom kernel. |
| Install an optional feature | **Optional extras** | Shows its current state and runs only that installer. |
| Repair a core component | **Maintenance and recovery → Core component installer** | Opens the advanced individual-component menu. |

**Optional extras** numbers the visible choices in order within the grouped
menu. Numbers can change with the printer model, probe setup or removal of
legacy Axis Twist. Use the labels on the current screen. Batch install has
its own numbered list.

The guided installers run dependencies in order. Before each step, the menu
checks the installed state and skips completed components. The final summary
reports installed, skipped, and failed steps.

### Return to stock PR Touch

**Experimental. Hardware testing is pending.** This separate, supervised
operation is for the K2 Plus (F008) on 1.1.8.0 or 1.1.8.2 with a verified
Cartographer V4 6.2.0 setup. Run the matching stock kernel (USB bridge)
or the dual-slot custom kernel (native USB) with the same slot selected for
next boot. One-time boots and legacy custom builds are unsupported.
It leaves both firmware slots and the next boot selection alone. Fresh stock
installs still use **Stock probe**. Existing users get the menu entry through
**Update installer**. Updating alone never changes the probe.

1. Complete any pending setup review. Verify the stock PR Touch hardware
   is intact and connected. Leave Cartographer connected for the initial
   checks. Keep the printer idle with 3DO video and all heaters off. Wait
   for the hotend to drop below 50 °C. The bed and chamber may still be
   cooling. Axes may already be homed. Stay at the printer throughout.
2. Choose **Install or change setup → Return to stock PR Touch**. Review
   the plan before typing `RETURN PR TOUCH` for the first conversion or
   `RESTORE PR TOUCH` for a saved profile. Enter cancels. The installer
   saves a verified backup on UDISK and restores the matching factory
   probe section and drivers. It removes Cartographer services, the plate
   selector, touch offsets and obsolete meshes. With no previous PR Touch
   profile, material Z offsets start at zero and shared tuning stays in
   place. A saved profile restores its own offsets and meshes. If the
   nozzle camera was removed, AI protection stays enabled and Klipper
   stops waiting for Cartographer USB at startup.
3. Wait for **Files staged**. Do not home, print or issue a software
   restart. Power off completely. Disconnect Cartographer while off and
   check the stock hardware. Power on and reopen the installer. Choose
   **1** only after a full power cycle. A changed boot ID alone cannot
   distinguish a cold boot from a software reboot.
4. Wait for verification of the running probe, expected meshes and offset,
   homing guard and installed components. The installer refreshes the stock
   OTA baseline after these checks. Supervise the first homing and a fresh
   full-bed mesh. Check the result and calibrate the first layer before
   resuming normal printing. Keep the same kernel selected throughout.

If interrupted, reopen the installer. **0** leaves recovery pending.
**2** offers rollback before the new baseline is committed. Confirm cold
and idle, then type the displayed phrase for the setup you left. After
restoration, power off, reconnect or disconnect the scanner as directed
while off, power on and verify through the installer.
If a check reports conflicting edits or a damaged backup, leave the printer
stopped and inspect the log. Avoid editing files, updating or switching
kernels while recovery is pending.

The pending backup is under
`/mnt/UDISK/root/.k2-improvements/installer-state/stock-probe-pending/`.
Successful verification retains it as `stock-probe-backup-<timestamp>/`.
Both stages log to `/mnt/UDISK/printer_data/logs/k2-installer.log`.

### Switch back to a saved probe setup

On either supported K2 Plus kernel above, confirming a conversion
automatically saves and verifies the outgoing setup before changes begin.
The running kernel determines the USB route even if the saved profile came
from the other kernel. Native USB requires a matching launcher already
installed for this slot and the saved scanner configuration. If missing or
mismatched, switch to stock before starting the restore. A first
**Convert stock setup to Cartographer** installation requires stock and backs
up a verified stock setup. With no saved Cartographer profile, follow
the normal installation and calibration steps.

You can start either conversion with homed axes once the printer is idle,
3DO video is off and the hotend is below 50 °C. All three heaters must
report zero target and zero power. The bed and chamber may still be warm
while staging. For verification after the full power cycle, leave the axes
unhomed and wait until all three temperatures are below 50 °C.

To return, choose **Install or change setup → Restore saved Cartographer
setup** or **Return to stock PR Touch**. Review the saved settings and
differences. Confirm with `RESTORE CARTOGRAPHER` or `RESTORE PR TOUCH`.
Wait for **Files staged**, power off fully and connect or disconnect
the scanner as directed. Power on and reopen the installer to verify.
Supervise homing and run a fresh full mesh before printing.

Each profile includes the full `printer.cfg` and a separate copy of its
`SAVE_CONFIG` block. Returning restores that probe's saved calibration,
mesh profiles and shared saved values such as input shaping and heater
tuning. It also restores managed settings including overrides, M191,
material offsets, KAMP and plate workflow settings where installed.
Changes made to those settings on the other probe stay in its own backup.
Unsaved runtime changes are excluded.

Restoring Cartographer adds its updater include to the current
`moonraker.conf` so other services added since conversion stay configured.
Conflicting Cartographer registrations stop the restore for review. Rollback
restores the Moonraker configuration from just before the attempted switch.

Use the same printer, firmware, scanner, mount, wiring, nozzle, bed and
CFS arrangement. The installer checks printer and firmware identity,
compares hardware configuration and checks scanner identity on return.
It cannot detect every physical change. If anything changed, cancel and
review the setup before reusing calibration.

Profiles live separately from OTA and pending recovery backups under
`/mnt/UDISK/root/.k2-improvements/installer-state/probe-profiles/`.
The files are `cartographer.zip` and `stock-probe.zip`. Each changed
backup retains the prior version as `*.previous.zip`. A damaged or
incompatible profile stops the conversion for review.

## Main menu reference

| Item | Purpose |
|---:|---|
| 1 | Show installation, firmware, Cartographer, component, and extras status. |
| 2 | Install, repair, or change the printer setup path. |
| 3 | Open Cartographer firmware, recovery, mount-offset, and calibration tools. |
| 4 | Install optional hardware, print-workflow, and security extras. |
| 5 | Open component repair, protected restart, update review, PR Touch cleanup, and factory-reset tools. |
| 6 | Update installer files, review applicable component migrations, and apply selected repairs. |
| 7 | Check for newer installer files without downloading or installing them. |
| 0 | Exit. |

The installer does not contact GitHub automatically when opening the main
menu. Item 6 initially shows `NOT CHECKED`; use item 7 to refresh its installer
update status. Pending component actions remain visible alongside that result.
A failed or timed-out check shows `CHECK FAILED`, not an up-to-date result.
Changing the local branch or commit resets the check status to `NOT CHECKED`.

Cartographer hardware and firmware labels share one read-only lookup per panel.
When live MCU metadata is unavailable, only the last and first 256 KiB of
`klippy.log` are searched; a large print log never triggers a full-file scan.
If neither section contains a version, the labels show `unknown`. Item 7 reuses
the current probe labels; returning from probe tools refreshes them. These
display changes require no component migration or printer restart.

States are displayed as words so they remain meaningful without terminal
color:

- Green: `INSTALLED` or `COMPLETE`
- Gray: `NOT INSTALLED` or `AVAILABLE`
- Yellow: `REQUIRES ...`, `INCOMPLETE`, or `RECOVERY`
- Red: `DESTRUCTIVE`

Returning an active Cartographer setup to stock PR Touch is a planned recovery
workflow and is not currently enabled.

## Installed core components

The Cartographer path adds Cartographer and its cleanup step. The stock path
omits those components.

| Component | Purpose |
|---|---|
| Entware | Package toolchain used by the installers. |
| [better-root](./installer/extras/better-root-safe/README.md) | Moves root's home to persistent UDISK storage without terminating the installer session. |
| [better-init](./features/better-init/README.md) | Loads the persistent profile environment. |
| skip-setup | Preserves Jacob's first-run wizard bypass. |
| [Moonraker](./features/moonraker/README.md) | Mainline-based Klipper API server. |
| [Fluidd](./features/fluidd/README.md) | Updated printer web interface. |
| [screws_tilt_adjust](./features/screws_tilt_adjust/README.md) | Manual bed-screw adjustment support. |
| Cartographer | Probe support and K2-specific Klipper patches; Cartographer path only. |
| abort_homing | Adds the [Klipper endpoint for stopping a homing move](./features/abort_homing/README.md). |
| [Protected SAVE_CONFIG restart](./features/save-config-restart/README.md) | Lets Klipper write the configuration and complete its stock host restart, then performs one guarded firmware reset and waits for K2 motor initialization. |
| [Macros](./features/macros/README.md) | Installs `START_PRINT`, `M191`, bed-mesh, and overrides support. |

Optional quality-of-life and hardware-specific features are deliberately
excluded from the guided core installation paths.

## Update your slicer's machine start G-code

> [!IMPORTANT]
> Whether you use **stock PR Touch** or **Cartographer**, update each printer
> preset you use in **OrcaSlicer or Creality Print**, even without KAMP.
> The printer installer can't edit the presets on your computer.

On the **K2 Standard**, use the [K2 Standard templates](./installer/extras/kamp-adaptive-purge/slicer-templates/README.md#k2-standard-f021)
for both fixed and adaptive purge. Follow the [K2 first print steps](./K2-STANDARD.md#stock-probe-setup)
for the stock probe or [Cartographer setup](./K2-STANDARD.md#cartographer-setup) for a fitted probe.

On the **K2 Pro and Plus**, the `START_PRINT` macro uses the chamber target for print preparation and the
filament type to select the material's Z offset. A separate `M191` command
doesn't pass the chamber target to `START_PRINT`.

1. Open the printer preset for your model and nozzle. Save a user copy so
   you can keep the original preset. Open **Machine G-code → Machine start G-code**.
2. Choose **one** of the following options.
   - **Standard purge and default plate settings** — Replace only the existing
     `START_PRINT` line with the line below. Keep the quotes around the material
     value and leave the tool selection and purge commands in place.

     ```gcode
     START_PRINT EXTRUDER_TEMP=[nozzle_temperature_initial_layer] BED_TEMP=[bed_temperature_initial_layer_single] CHAMBER_TEMP=[overall_chamber_temperature] MATERIAL="{filament_type[initial_tool]}"
     ```

   - **KAMP adaptive purge or automatic plate selection** — Replace the entire
     **Machine start G-code** block with the template matching your slicer and
     installed options. Choose [K2 Plus](./installer/extras/kamp-adaptive-purge/slicer-templates/README.md#k2-plus),
     [K2 Pro with OrcaSlicer](./installer/extras/kamp-adaptive-purge/slicer-templates/README.md#k2-pro-orcaslicer)
     or [K2 Pro with Creality Print](./installer/extras/kamp-adaptive-purge/slicer-templates/README.md#k2-pro-creality-print).
3. Save the preset, select it in your project and **reslice**. Existing 3MF
   projects can retain older settings. Previously exported G-code won't change.
4. Open the exported `.gcode` file and find the `START_PRINT` command near the
   beginning. Check that it includes all four values. This example shows
   the output for PLA with a 35 °C chamber target.

   ```gcode
   START_PRINT EXTRUDER_TEMP=220 BED_TEMP=50 CHAMBER_TEMP=35 MATERIAL="PLA"
   ```

Continue with [stock PR Touch](#stock-pr-touch-first-print-preparation)
or [Cartographer calibration](#cartographer-mount-offsets-and-calibration).

## Stock PR Touch first-print preparation

Before the first print, create and save a bed mesh named `default` using the
same `[bed_mesh] probe_count` that will be active during printing. The stock
temperature-specific mesh workflow expects a compatible saved default mesh.

On the single-Z **K2 Standard**, follow the [K2 stock probe steps](./K2-STANDARD.md#stock-probe-setup).
On the single-Z **K2 Pro**, follow the [Pro bed-mesh steps](./features/macros/bed_mesh/README.md).
On the dual-Z **K2 Plus**, run the following commands in the Fluidd console.

```gcode
G28
Z_TILT_ADJUST
G28 Z
BED_MESH_CALIBRATE PROFILE=default
SAVE_CONFIG
```

Wait for the protected restart to report that Klipper and the K2 motor
controller are ready before issuing another movement command.

If `probe_count` changes, recreate and save `default` before printing. A `5,5`
default and a `19,19` configuration cannot be mixed, nor can a `19,19` default
be reused after changing the active configuration to `5,5`.

See the [bed-mesh guide](./features/macros/bed_mesh/README.md).

## Cartographer firmware and recovery

Firmware flashing is a separate explicit action because it requires the probe
to be connected and may require physical access.

### Normal USB/Katapult flashing

The normal flasher:

- Detects the connected V3 or V4 hardware
- Enters Katapult automatically when possible
- Offers checksum-verified firmware for the detected MCU family
- Writes and verifies the selected image

| Hardware | Full recommendation | Lite fallback |
|---|---|---|
| Cartographer V3 / STM32F042 | `6.1.0 Full` | `6.1.0 Lite` |
| Cartographer V4 / STM32G431 | `6.2.0 Full` | `6.2.0 Lite` |

On a confirmed V4.2, options **6 (6.3.0 Full)** and **7 (6.3.0 Lite)** add support for the onboard LIS2DW accelerometer. The installer enables these choices only after a fresh LIS2DW ID of 0x44. During a print the status panel uses the last successful board and firmware readings from the current connection. Leave the default at 6.2.0 Full if you use the K2's existing accelerometer. Selecting firmware does not change the input-shaper configuration.

Full is recommended for both printer models. Lite is a conservative fallback for
timing problems. V4 6.2.0 and 6.3.0 are offered only when the installed plugin source
matches the audited sensor-frequency implementation; refresh Cartographer from
the update menu if the firmware choice is unavailable. The older 5.1.0 and
6.0.0 images remain legacy rollback choices.

Cartographer installations use `probe_count: 50,50` and `speed: 150` in
`custom/overrides.cfg`. Speed `200` can be set when using Full firmware and
adequate sample coverage has been verified. The no-Cartographer template
remains `19,19`.

### Bundled STM32 DFU recovery

Use DFU only when normal USB/Katapult flashing cannot communicate with the
probe. V3 and V4 both appear as `0483:df11` in true STM32 DFU mode, so the
recovery menu requires manual hardware selection.

DFU recovery:

- Requires physically placing the probe into DFU mode using its pads
- Requires confirming V3 or V4 before writing
- Offers combined V3 6.1.0 Full and Lite recovery images, with 5.1.0 available for rollback
- Offers combined V4 6.2.0 Full and Lite recovery images, with 6.0.0 retained for legacy recovery
- Uses checksum-verified combined images bundled in the repository
- Writes Katapult and Cartographer firmware at `0x08000000`
- Does not require internet access during recovery

Selecting the wrong image requires reflashing the correct one. Some V3/Survey
boards may need bundled DFU recovery before a normal USB/Katapult write will
work. After DFU recovery, unplug/replug the probe or power-cycle the printer,
then rerun the normal flasher to verify communication.

Use STM32CubeProgrammer from another computer only if printer-side recovery
also fails. Read the complete
[Cartographer firmware guide](./features/cartographer/firmware/README.md).

## Cartographer mount offsets and calibration

The installer offers a mount picker after the automated Cartographer steps:

- **Stranula (default)** uses Y-homing spacers and has been tested on the Plus and Pro
- **JimmyV legacy:** untested; retains the documented 36 mm back-mount profile
- **JimmyV final without 3DO camera:** uses the published 12 mm profile
- **JimmyV final with 3DO camera:** uses the published 17 mm profile
- **Custom:** uses offsets entered by the user

Managed values are written to `overrides.cfg`, where they take precedence
without deleting inherited `cartographer.cfg` values. The tool retains only
the two newest `overrides.cfg.before-cartographer-offset-*` backups.

After the installer reports a successful firmware restart and K2 initialization
wait, follow the [Cartographer setup and calibration
guide](./features/cartographer/SETUP.md).
The mount, offsets, and calibration model must match the physical installation
and build surface.

## Optional extras

Most extras are installed from **Optional extras**. Cartographer offset setup
is under **Cartographer tools**, and PR Touch cleanup is under **Maintenance
and recovery**.

| Extra | Purpose |
|---|---|
| [Cartographer offset setup](./installer/extras/cartographer-offset-setup/README.md) | Choose Stranula, JimmyV legacy/final, or custom offsets for Cartographer. |
| Cartographer plate workflow ([macros](./installer/extras/cartographer-macros/README.md), [automatic selection](./installer/extras/surface-selection-wrapper/README.md)) | Reveals the four named plate selectors and installs slicer-driven surface selection; the default selector and shared actions are installed with Cartographer. |
| [Global Carto Touch Z Offsets](./installer/extras/global-touch-offsets/README.md) | Adds a live editor for saved Cartographer Touch-model `z_offset` values; requires the combined Rcpilot33 Fluidd build. |
| [Remove legacy Axis Twist](./installer/extras/axis-twist-removal/README.md) | Manual Extras action shown only when ATC is detected; never included in Apply all updates. Backs up ATC files/calibration, restores the firmware-matched stock probe, preserves Cartographer XY offsets, and performs the protected restart. The option disappears after removal. Re-mesh and recheck Z offsets afterward. |
| [KAMP adaptive purge](./installer/extras/kamp-adaptive-purge/README.md) | Installs the patched adaptive purge workflow and slicer templates. |
| [Plate-aware saved meshes](./installer/extras/plate-aware-mesh/README.md) | Separates stock PR Touch meshes by slicer plate choice, bed temperature, and chamber temperature. |
| [R3MEN bed profile](./features/r3men-bed/README.md) | Adds the R3MEN graphite-bed thermistor profile. |
| [Stock nozzle camera stream](./installer/extras/nozzle-camera/README.md) | Streams the factory K2 Plus nozzle/AI camera in Fluidd with a 10-minute automatic shutoff. |
| [3DO nozzle camera controls](./installer/extras/3do-camera/README.md) | Adds the USB V2.5 camera to Fluidd, with manual or print-controlled video and buttons for LEDs, focus, zoom and image settings. |
| [Secure Auth](./features/secure-auth/README.md) | Disables SSH password login only after detecting a valid-looking public key. |
| [PR Touch cleanup](./installer/extras/prtouch-cleanup/README.md) | Removes an orphan `[prtouch_v3]` `SAVE_CONFIG` header. |

Follow the [Secure Auth key guide](./features/secure-auth/SETUP.md) and test the
key in a second terminal before disabling password login.

## Updating

Use **6. Update installer → Update and review required actions**. The updater
records the old and new revisions, detects which affected components are
installed, and opens a results screen. From there you can apply one repair,
apply all recommendations, read the reasons, or finish later. The same pending
list is available under **Maintenance and recovery → Review installer update
actions**.

The first tracker-aware update conservatively evaluates all earlier migration
entries because installations made by older releases have no completion
history. Recommendations for optional extras that are not installed are
filtered out. A successfully verified repair is recorded and will not be
offered again when the same migration later appears on another branch.

During a protected code reload, Klippy may reconnect automatically. Leave
the printer idle and wait for the installer. If Moonraker reports that it
couldn't send the reset because Klippy was disconnected, the installer waits
for Klippy and the K2 motors, confirms the printer is idle, then tries once
more. It checks both again after the reset. If recovery fails, the repair
stays pending. Power-cycle before homing or printing.

The KAMP migration preserves settings edited directly in the older
`custom/kamp_settings.cfg` by copying values into `custom/overrides.cfg` before
the maintained defaults are refreshed. Existing values in `overrides.cfg`
take precedence. Only settings exposed by the maintained KAMP settings workflow
are imported; upstream mesh, dockable-probe, and Smart Park defaults remain in
the maintained defaults file instead of becoming permanent user overrides.

You may also rerun either bootstrap command, or update the checkout manually:

```sh
cd /mnt/UDISK/root/k2-improvements
git pull --ff-only
```

The update is intentionally fast-forward-only. If tracked installer files have
local modifications, the updater lists them and offers to save the edits as a
patch before restoring the tracked checkout to its current commit. Untracked
files are left alone. Declining the recovery prompt stops the update without
changing anything. Saved patches are kept under
`/mnt/UDISK/root/.k2-improvements/installer-state/updater/`.

Updating the repository does not by itself reload already active macros or
Klippy Python modules. When an update changes installation wiring or a managed
copy, rerun each affected installer:

- use **Maintenance and recovery -> Core component installer** for a changed
  core component such as **Macros**, **Cartographer**, `screws_tilt_adjust`, or
  `abort_homing`;
- use **Optional extras** to reinstall a changed extra such as KAMP; and
- wait for the installer-requested protected restart to complete before the
  next `G28`.

Configuration-only changes use the protected firmware restart. Components
that replace Klippy Python code perform a protected host reload followed by
firmware-reset recovery and the K2 initialization wait. A full guided setup
normally skips components already detected as installed, so use the individual
component or extra installer when the purpose is to refresh existing files.

When the installed path is already a symlink to the updated repository and no
new include, generated copy, or installation step was added, reinstalling is
not necessary. Use one of these actions under **Maintenance and recovery**:

- **Apply macro or printer-setting updates** reloads `.cfg` files, resets the
  connected MCUs, and waits for K2 initialization.
- **Apply Klipper feature-code updates** starts a fresh Klippy process for
  existing Python-module symlinks, then performs firmware-reset recovery and
  waits for K2 initialization.

Both actions require explicit confirmation because they stop an active print.
If a commit added a module, include, generated file, or changed installer
wiring, rerun the affected component installer instead.

Feature installers can create backup files beside managed configuration files.
These backups are not intended to remain inside the Git repository. The
current surface-selection installer stores its backups outside the repository
so they do not block later updates.

Factory-reset workflows clear the updater completion records so a replacement
installation does not inherit the previous installation's migration state.

### Recover after a firmware OTA

After a firmware OTA, open the existing installer. If the menu already flags
a firmware change and needs a newer installer, use **6 → 3, Update installer
files only**, then **6 → 1** after the menu reloads.
Before the menus open, it checks the Entware packages and tools, SFTP, PATH,
boot links, root home, printer directories and installer checkout. It offers
to repair missing prerequisites. If the checkout itself cannot launch, rerun
the bootstrap for your installed branch.

Before a no-wipe OTA, choose **6 → 5, Save current setup before a firmware OTA**.
This captures the installed options and checks the archived settings against the
live files, even when component updates are pending on the current firmware.
The first successful setup verification also creates a settings backup. Use
**6 → 5** again after tuning to capture the latest values. The archive lives
in `/mnt/UDISK/root/.k2-improvements/installer-state/updater/` and contains
the setup inventory and the following files from `config/custom/` when present:
`overrides.cfg`, `cartographer.cfg`, `prtouch_global_z.json`,
`plate-workflow-slicers.json`, and `kamp_settings.cfg`.

During recovery, the review compares those files before component repairs.
For each difference, choose **y** to restore the saved file, **k** to keep the
current state, or **Enter** to return and review later. Accepted restores take
effect with a protected restart. Recovery keeps the pre-OTA archive. An explicit
new backup retains the preceding one as `.previous.zip`. The printer's active
`printer.cfg` continues to supply its native calibration and `SAVE_CONFIG` values.

Open **6 → 1** when the installer flags a firmware change. It compares the
local installation with the saved setup and lists repairs for the
stock probe or Cartographer and the previously installed extras. The local
review works offline. Repairs that download missing packages require network
access. If JimmyV nozzle-camera protection needs repair, the review asks which
USB connector powers the probe. Select the matching wiring to restore protection
and continue verification, or choose **Back** to leave the repair pending.
When **6 → 1** updates an older installer, the reloaded menu opens
the first setup review automatically. Confirm the probe setup
and add any previously installed extras that the scan could no longer find.
Use **6 → 4, Review and restore saved settings**, to run the same review after a same-version firmware reinstall.
The installer records the new firmware only after the checks pass, including
Klipper Ready, macro registration, Fluidd macro grouping and the Moonraker updaters.

The stock-probe and Cartographer setup runs, OTA reviews, menu bootstrap
repairs and individual core component installs write their terminal output to
`/mnt/UDISK/printer_data/logs/k2-installer.log`. The next run rotates a log
over 1 MiB to `k2-installer.log.1`. For an error in the separately
downloaded bootstrap, capture the SSH output.

## Factory reset and cleanup

> [!WARNING]
> If you have [multiple CFS units](#multiple-cfs-units), record their numbers
> before either reset. Verify them on the touchscreen afterward, even if you
> left the cables in place.

**Maintenance and recovery → Factory reset and cleanup tools** offers a dry
run and two separately confirmed destructive reset paths:

1. **Improved cleanup + Creality factory reset** preserves
   `/mnt/UDISK/root` and `/mnt/UDISK/bin`, removes most other top-level UDISK
   directories—including `/mnt/UDISK/printer_data` and `/mnt/UDISK/opt`—and
   then sends `all` to Creality's `wipe.sock`. Removing `/mnt/UDISK/opt` also
   removes Entware and its installed packages. Review the dry run first. If a
   targeted directory cannot be removed, the confirmed Creality reset still
   runs and reports that third-party files may remain. A failed counter
   backup or verification stops the reset request.
2. **Creality factory reset only** sends `wipe.sock all` without pre-deleting
   UDISK directories. Third-party files that Creality does not remove may
   remain afterward.

Before either reset, record the touchscreen hours and download
`/mnt/UDISK/creality/userdata/config/user_data_not_deleted.json` to a computer.
Keep each printer's file separate and unedited. The stock reset controls
what survives reboot. Check the touchscreen hours again after setup.

Improved cleanup leaves that file in place and verifies a separate copy at
`/mnt/UDISK/root/k2-print-hours.XXXXXX/user_data_not_deleted.json` before
removing anything. The installer prints the unique backup path. If the file
is absent, cleanup warns and proceeds without a backup. The preview makes
no changes. Individual print records are cleared during improved cleanup.

Both paths are destructive. Configuration, custom macros, saved meshes, logs,
and backups may be removed. On success, `wipe.sock` normally returns `ok` and
the printer reset terminates the SSH session. A remaining menu session with a
large failure banner means the reset did not complete.

### Firmware reinstall does not always restore a clean state

Reinstalling or changing Creality firmware may leave persistent configuration
or modified files under `/mnt/UDISK`. If the printer still enters the same
Klipper error state after a firmware reinstall, inspect
`/mnt/UDISK/printer_data/logs/klippy.log` rather than assuming the firmware
image itself is defective.

The generic touchscreen code `XS3002` only reports that Klipper entered an
error state. One confirmed case followed an incomplete reset that never reached
Creality's wipe service; a later firmware install then started with mismatched
persistent files. Do not copy arbitrary upstream Klipper modules onto the
printer because Creality's build contains vendor-specific interfaces.

See the [XS3002 recovery entry in the FAQ](./FAQ.md) for diagnostic commands,
the confirmed failure sequence, and the validated recovery.

## Additional help

- [FAQ and troubleshooting](./FAQ.md)
- [Firmware compatibility by printer model](./README.md#validated-firmware)
- [Bed measurement and aluminium-tape shimming](./bed_leveling)
- [Cartographer setup and calibration](./features/cartographer/SETUP.md)
- [Update your slicer's machine start G-code](#update-your-slicers-machine-start-g-code)
- [Material Z offsets and `START_PRINT`](./features/macros/start_print/README.md#slicer-setup)
