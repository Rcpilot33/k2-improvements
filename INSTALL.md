# Complete Installation and Recovery Guide

For a first installation, [back up the printer](#before-installation),
[run the bootstrap for your model](#bootstrap), then [choose your probe setup](#choose-the-setup-path).
Before printing, [update your slicer's machine start G-code](#update-your-slicers-machine-start-g-code),
then follow the instructions for [stock PR Touch](#stock-pr-touch-first-print-preparation)
or [Cartographer calibration](#cartographer-mount-offsets-and-calibration).

Already running K2 Improvements? Go directly to [optional extras](#optional-extras),
[installer updates](#updating), or [firmware OTA backup and recovery](#recover-after-a-firmware-ota).

> [!IMPORTANT]
> **The menu installer supports the Creality K2 Plus (F008) and K2 Pro (F012).**
> Both printers use the same install command. The installer detects the model.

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
`CR0CN240110C10` for the Plus or `CR0CN200400C10` for the Pro.

On the K2 Plus, the installer is expected to work from `1.1.3.13` through
`1.1.8.0`, inclusive. OTA review offers repairs that replace firmware files
throughout that range. For a new Plus installation, choose `1.1.5.2` or later
within the range for the stock firmware fixes introduced in `1.1.5.2`.
On the Pro, OTA review offers these repairs on `1.1.5.5` and `1.1.8.3`.
See [firmware compatibility by model](./README.md#validated-firmware).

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

Run this command over SSH on the K2 Plus or K2 Pro.

```sh
python3 -c 'import urllib.request; urllib.request.urlretrieve("https://raw.githubusercontent.com/Rcpilot33/k2-improvements/main/bootstrap.sh", "/tmp/bootstrap.sh")' && sh /tmp/bootstrap.sh --menu
```

The `--menu` path asks whether to open the installer after bootstrap. Enter
`y` to continue. A blank answer, `n`, or input failure finishes bootstrap
without opening the menu.

Choose **1. Status and diagnostics** to see which components are installed.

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
current checkout on both K2 Plus and K2 Pro, with either probe setup.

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
| Install an optional feature | **Optional extras** | Shows its current state and runs only that installer. |
| Repair a core component | **Maintenance and recovery → Core component installer** | Opens the advanced individual-component menu. |

**Optional extras** numbers the visible choices in order within the grouped
menu. Numbers can change with the printer model, probe setup or removal of
legacy Axis Twist. Use the labels on the current screen. Batch install has
its own numbered list.

The guided installers run dependencies in order. Before each step, the menu
checks the installed state and skips completed components. The final summary
reports installed, skipped, and failed steps.

The stock installer does not remove an existing Cartographer installation or
convert a Cartographer printer back to stock PR Touch. It stops when
Cartographer is detected.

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

The `START_PRINT` macro uses the chamber target for print preparation and the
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
| [Stock Chamber Camera Optimization](./installer/extras/stock-chamber-camera/README.md) | Experimental continuous USB pacing for verified K2 Plus cameras. Starts at idle boot and stays active during viewing and printing. Includes stock recovery. |
| [Automatic reporting photos](./installer/extras/reporting-photos/README.md) | Opt in to block known print and error reporting stills on K2 Plus 1.1.8.0. Leaves cloud settings alone. Existing images may still upload. |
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

### Memory management (experimental K2 Plus option)

On K2 Plus firmware **1.1.8.0**, open **Maintenance and recovery → Memory
management** (7 with Cartographer, 6 with the stock probe). This replaces
the page cache submenu on that firmware. An installer update alone leaves
the option uninstalled. Keep the printer idle with heater targets at zero
for installation and removal. Both perform a protected Klipper restart.

1. **Install or update** enables Klipper log batching and a 15-minute idle
   clear unless previously disabled. It keeps the restart setting.
2. **Statistics** shows the current Normal-zone block counts, capacity and
   system-wide allocation stalls since boot. The total includes all reported
   zones. Compare readings before and after a test to count new stalls.
   The counter does not measure delay or identify which process waited.
   This read-only view also works without the memory management add-on.
3. **Clear once** requests one guarded clear.
4. **Automatic idle clearing** turns the timer on or off independently.
5. **Clear after firmware restart** controls the one-time clear after a
   successful firmware reset. With memory management installed this includes
   **Firmware Restart** in Mainsail or Fluidd and the `FIRMWARE_RESTART`
   command. Without it, only protected restarts qualify, including the final
   reset after protected SAVE_CONFIG. The setting defaults to off.
6. **History** shows the last 20 verified managed clears this boot.
7. **Uninstall** removes both timers and log batching, and turns off
   printing clears. It keeps the idle and restart preferences. To stop
   restart clears as well, turn off option 5.
8. **Clear during printing** is experimental and **off by default**.
   Enabling it allows a clear at most every 15 minutes during steady
   printing. A timing stall could spoil a print. Test with a supervised
   print you can afford to lose. The switch takes effect without a restart
   and persists through updates, protected restarts and power cycles.

The Klipper extra loads on each power cycle, host restart and firmware
restart. It batches selected repetitive INFO records and matching CFS
diagnostics, including while printing. It keeps record order and hands
other messages to the stock handler immediately. Batches are limited to
4 KiB with target waits of 100 ms for INFO and 10 ms for paired diagnostics.
An abrupt power loss can lose the last buffered records.

With option 5 on, a standard firmware reset leaves a one-time request in
`/var/run/k2-memory-firmware-restart`. If reconnection fails and Klippy
relaunches, the first instance to reach Ready within two minutes on the
same boot can pick it up. From Ready, the worker checks every ten seconds
for up to one minute for the motors to be ready and the printer to be
quiet. A print detected during this window cancels the request. A verified
clear appears as `firmware-restart` in option 6. Power-on and host-only
restarts do not create requests. The installer handles protected resets
itself after its final checks, so they clear only once.

The first idle clear is due 15 minutes after Klipper starts. An idle,
manual or restart clear resets that interval. All three require
ten quiet seconds with no active or paused print, pending motion, busy
G-code handler or probing. Manual heating is allowed. Printing clears
leave an overdue idle clear pending for cooldown.

Option 8 requires at least 15 minutes of printing and 15 minutes since
the last clear. The printer must report an active, unpaused file between
the first and last layers. Missing layer data defers clearing. The helper
checks heater stability, camera capture activity, at least two seconds
of buffered motion and two recent Klipper statistics samples for stalls
and communication errors. It checks again after syncing writes.

The 15-minute timers wait for at least 64 MiB in Buffers, less than 4 MiB dirty
and no active writeback. The worker retries an overdue check every ten
seconds while eligible. Missed intervals never accumulate. No separate
UDISK flush runs. Manual and restart clears do not require the buffer
threshold. History labels clears as `scheduled` (idle), `printing`,
`firmware-restart` (standard) or `manual/restart` (manual or protected).

Print status and Stats freshness use Klipper's own reactor clock. Creality's
clock can be slightly ahead of Python's monotonic clock; this no longer falsely
defers otherwise eligible maintenance. Stale and future readings are still
rejected in the correct clock domain.

**View maintenance history this boot** also shows why an attempt was deferred,
including writeback, dirty/buffer thresholds, camera activity, timing, heater
stability and print eligibility. Deferrals are recorded at most once per minute
and retain the last 20 entries in `/var/run/k2-memory-deferred`. Successful clears
remain in `/var/run/k2-memory-history`; deferred attempts never reset the cooldown.
Both logs describe the current boot and are bounded. A logging failure leaves
maintenance retries running.

These checks sample printer activity. A new move could start after the
last check. Rebuilding cache can briefly increase CPU and disk activity.
This experiment does not guarantee defragmentation or prevent OOMs.
The independent memory diagnostics recorder and camera options are unchanged.
For an existing installation, use **Update installer / apply updates**
while idle with heater targets at zero and apply the recommended Memory
management refresh. It performs a protected restart and verifies the
running 15-minute timer, standard restart support and clock/deferral-history
revision. Check for **Active**. Existing installations receive this refresh via
the new `k2-plus-memory-status-clock-v7` migration; completed older migrations
remain recorded. Failed refreshes stay pending for retry.
All three settings are preserved. If option 5 was on, it now covers
standard firmware restarts too.

### Page cache maintenance on other supported firmware

Open **Maintenance and recovery > Page cache maintenance** (7 with
Cartographer, 6 with the stock probe). Option 1
runs a single clear after confirmation. Option 2 turns automatic clearing
on or off. It starts **off**. Enabling it does not run a clear immediately.

Automatic mode runs once after the final successful protected firmware
restart, including installer code reloads and protected SAVE_CONFIG.
Deferred or failed restarts skip it. A skipped or failed clear does not
change the restart result. There is no timer or print-end trigger.

Both modes require Klipper and the motors to be ready, the printer idle,
no active or paused print, and zero heater targets. The tool checks again
after syncing writes. It drops only clean file cache and reports the
Normal zone's free 16 KiB blocks and capacity before and after. Capacity
includes potential splits of larger blocks. It is an upper bound.

Use this experimental option for troubleshooting. It can briefly increase
CPU and disk activity. It does not compact memory or guarantee protection
from out-of-memory failures. The [Linux kernel documentation](https://docs.kernel.org/admin-guide/sysctl/vm.html#drop-caches)
describes the cost of rebuilding cache.

### K2 Plus kernel and firmware

Open **Maintenance and recovery → Kernel and firmware** on the K2 Plus.
The menu shows the firmware version, current kernel and next boot selection.
Both slots can contain stock firmware. For partition details, open
**5. Advanced diagnostics**.

New installations include the menu. Existing installations get it through
**Update installer / apply updates**. Neither path installs a kernel,
selects a slot or enables an extra. The K2 Pro menu is unchanged.

**Switching works without a custom kernel.** This experimental version
recognizes two matching stock K2 Plus 1.1.8.0 images, or stock A paired
with the tested 8 ms custom B. Both root filesystems must match the
verified 1.1.8.0 image. Unknown images, mixed firmware versions, unfamiliar
boot settings or a pending update block switching. Two stock slots keep
the existing probe setup, including No-Carto. Only custom B needs the
native Cartographer launcher. A verified image does not guarantee startup.

**3. Check for kernel updates** refreshes the indicator beside option 1.
It reads bootB (p5) even when A is running. For the current custom image it
checks the selected K2 Improvements branch on GitHub for compatible release
metadata. It never downloads an image, changes slots or restarts the printer.
The result lasts for this visit to the kernel menu. Reopening the menu or
changing installer revision or firmware requires a fresh check.

| Option 1 status | Meaning |
|---|---|
| NOT CHECKED | No result yet, or the firmware or image could not be identified. |
| INSTALLED | B matches the custom image supported by this installer. An offline warning means the remote release could not be confirmed. |
| NOT INSTALLED | B contains the recognized stock kernel. |
| UPDATE AVAILABLE | B contains a recognized older custom build. If prompted, update the installer through main menu 6 and check again. |

#### Switching kernels

1. Keep the printer cool, idle and unhomed. Stay with it and have receive-only
   UART and FEL recovery equipment available. There is no automatic rollback.
2. Choose **2. Switch kernels** and check the current and destination kernels.
   Press **Enter** to cancel. Answer **y** to verify both slots, save the
   destination as the default for future boots and reboot Linux. SSH will
   disconnect. If a save or readback fails, keep the printer powered on and
   inspect the settings before proceeding.
3. After startup, check the screen, motors and connected CFS units. Reconnect
   and open **5. Advanced diagnostics → 1. Verify both slots and the probe**.
   **Never start a firmware change while the current and saved slots differ.**

For manual control, **Advanced diagnostics** options **2** and **3** select
A or B. Type `SWITCH A` or `SWITCH B` to save the selection. After verification,
type `REBOOT A` or `REBOOT B` to reboot Linux, or press **Enter** to power
cycle manually when ready. A Klipper restart leaves the Linux kernel running.

#### Optional custom kernel installation

Only use this on the qualified K2 Plus 1.1.8.0 setup with Cartographer V4
6.2.0 on the tested nozzle USB port. Start on stock A with A saved. Keep
the printer idle, cool, unhomed and powered throughout. This path has
been tested offline with a simulated boot partition.

1. Copy the separately supplied `k2-plus-1.1.8.0-8ms.img` to
   `/mnt/UDISK/`. Its SHA-256 must be
   `49e5906d2c11e31e7cd8ec0200ba570ca0d23ffaf28bef96bc47fdbaf5dc8e33`.
2. Choose **1. Install or update custom kernel**. Confirm with
   `INSTALL B` only after reviewing the checks. The installer stages the
   launcher, verifies a backup of the existing boot image at
   `/mnt/UDISK/k2-bootB-<sha256>.img`, then writes and reads back p5.
   Stock A, both root filesystems, the current probe link and saved boot
   selection stay unchanged. An already verified installation skips the write.
3. On a write or readback error the installer attempts to restore and verify
   the original p5. Power loss can prevent recovery. If interrupted, stay on
   A and preserve the backup. Do not select B until verification passes.
4. To use the new kernel, choose **2. Switch kernels** and follow the
   boot checks above. Switching back to A leaves the B image in place.

#### Creality firmware changes

**Advanced diagnostics → 4. Check firmware update destination** reports the
behavior of the recognized local updater. It cannot control updates launched
elsewhere. Direct updates from custom B would replace recovery slot A and
remain unverified. To save settings separately, use **Advanced diagnostics →
5. Save current setup before a firmware change**.

Choose **4. Prepare for Creality firmware update** in the kernel menu.

- On B, the menu offers to switch to stock A and reboot Linux. After startup,
  verify A, then run **4. Prepare for Creality firmware update** again.
- On A, the installer checks the setup and saves the existing settings.
  When prompted, type `PREPARE A` to restore the factory fastboot handler
  and select A in both settings copies. The installer verifies each save
  and can resume after a partial preparation when both records remain valid.
  This preparation has been tested on copies of the settings only.

Select firmware using the printer or USB. Check compatibility with the exact
package before proceeding. The menu leaves Creality firmware installation
to the printer. Downgrades remain unverified. A Creality update from A can
overwrite custom B, including its root filesystem. After any firmware change,
use **Advanced diagnostics → 6. Review setup and restore saved settings**
and verify the new installation.
Do not assume the previous custom kernel still works with the new firmware.

### Recover after a firmware OTA

After a firmware OTA on a configured K2 Plus or Pro, open the existing installer.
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

## Legacy entry points

The K2 Pro uses `menu.sh`. The K2 Plus also accepts these legacy entry points.

```sh
sh /mnt/UDISK/root/k2-improvements/gimme-the-jamin.sh
sh /mnt/UDISK/root/k2-improvements/no-carto.sh
```

The menu paths are recommended because they report status, skip completed
work, enforce prerequisites, and provide clearer recovery instructions.

## Additional help

- [FAQ and troubleshooting](./FAQ.md)
- [Firmware compatibility by printer model](./README.md#validated-firmware)
- [Bed measurement and aluminium-tape shimming](./bed_leveling)
- [Cartographer setup and calibration](./features/cartographer/SETUP.md)
- [Update your slicer's machine start G-code](#update-your-slicers-machine-start-g-code)
- [Material Z offsets and `START_PRINT`](./features/macros/start_print/README.md#slicer-setup)
