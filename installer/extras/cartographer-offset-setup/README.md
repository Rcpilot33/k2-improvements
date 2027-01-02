# Cartographer Mount Offset Setup

After selecting a JimmyV mount, configure **Optional extras -> JimmyV AI /
nozzle USB power protection** to disable factory nozzle-camera AI. Explicitly
enable its USB-power mode only if Cartographer is wired to the switched
factory nozzle-camera USB connector. A mount selection alone does not imply
that wiring choice.

Switches among the Stranula/default, JimmyV legacy, and JimmyV final Cartographer
mounts by editing only `custom/overrides.cfg`. It never modifies
`custom/cartographer.cfg` or `printer.cfg`.

## Profiles

### Stranula/default

Download the [mount, shroud and spacers](https://www.printables.com/model/1198696-k2-plus-cartographer-mount-shroud-and-spacers) from Stranula on Printables.

On the K2 Pro (RC3), the Stranula mount fit with the spacers installed and
just cleared the closed door.

The installer removes only these mount-related keys from `overrides.cfg`:

- `[cartographer] x_offset` and `y_offset`
- `[bed_mesh] mesh_min` and `mesh_max`
- `[stepper_y] position_endstop` and `position_min`

With those overrides absent, the values in `cartographer.cfg` are effective:

| Setting | Value |
| --- | --- |
| `cartographer y_offset` | `-15` |
| `bed_mesh mesh_min` | `10, 5` |
| `bed_mesh mesh_max` | K2 Plus `340, 330`, K2 Pro `290, 280` |
| `stepper_y position_endstop` | K2 Plus `-0.4`, K2 Pro `-0.7` |
| `stepper_y position_min` | K2 Plus `-0.4`, K2 Pro `-0.7` |

The Stranula homing coordinate is the stock Y endstop plus the nominal
5.8 mm spacer thickness. RC3's stock endstop is `-6.5` mm.
Physical homing passed on RC3 running `1.1.8.3`.

### JimmyV legacy back-mount

This profile has not been tested on printer hardware in this fork. The
installer retains the offsets from JimmyV's earlier mount documentation for
users who already have that mount:

| Setting | Value |
| --- | --- |
| `cartographer y_offset` | `36` |
| `bed_mesh mesh_min` | `5, 36` |
| `bed_mesh mesh_max` | K2 Plus `345, 340`, K2 Pro `295, 290` |

JimmyV also says to comment out the Stranula `[stepper_y]` values in
`cartographer.cfg`. Because this repository keeps `cartographer.cfg` unchanged,
the installer reads the stock `position_endstop` and `position_min` from
`printer.cfg` and writes them to `[stepper_y]` in `overrides.cfg`. The later
override has the same effective result.

### JimmyV final back-mount without 3DO camera

This profile uses the offsets from JimmyV's final published model page.

| Setting | Value |
| --- | --- |
| `cartographer y_offset` | `12` |
| `bed_mesh mesh_min` | `5, 12` |
| `bed_mesh mesh_max` | K2 Plus `345, 340`, K2 Pro `295, 290` |

The installer restores the stock `printer.cfg` stepper-Y values through
`overrides.cfg`, as described for the legacy profile.

### JimmyV final back-mount with 3DO camera

Use this profile for JimmyV's final mount with the 3DO v2 nozzle camera.

| Setting | Value |
| --- | --- |
| `cartographer y_offset` | `17` |
| `bed_mesh mesh_min` | `5, 17` |
| `bed_mesh mesh_max` | K2 Plus `345, 340`, K2 Pro `295, 290` |

The installer restores the stock `printer.cfg` stepper-Y values through
`overrides.cfg`, as described for the legacy profile.

Source for both final profiles: [JimmyV's final Cartographer rear-mount model](https://www.crealitycloud.com/model-detail/cartographer-rear-mount-3do-nozzle-camera?profileId=6a7b9ef075286de2e713afa8).

### Custom mount

The custom picker accepts:

- `x_offset` and `y_offset` (validated from -100 through 100)
- `mesh_min` and `mesh_max` as `X, Y` coordinate pairs
- Cartographer baseline or stock `printer.cfg` values for `[stepper_y]`

Custom values are written to `overrides.cfg`; `cartographer.cfg` remains
unchanged. Choosing the Cartographer stepper baseline leaves the `[stepper_y]`
keys absent from the overrides so the model's Stranula baseline remains effective.

Before showing the profile menu, the installer displays the current
`cartographer.cfg` X/Y offsets, mesh limits, and stepper Y values. These provide
a reference for custom-mount setup and become the custom-entry defaults when
the same key is not already present in `overrides.cfg`.

## Preservation and safety

When selecting a JimmyV preset, the picker compares any existing `mesh_max`
override with the printer's preset. Press Enter to keep tighter limits, or
answer **y** to reset both axes to the preset. The new mount and front travel
selection still determine `mesh_min`. For example, switching to the final 3DO
mount with front travel enabled sets `mesh_min: 5, 11` and can retain
`mesh_max: 340, 335` on the Plus.

Both maximum coordinates must exceed the model's center coordinates and
stay within the JimmyV preset. If the picker cannot carry over a value,
Enter cancels without changing the file. The Stranula and Custom choices
still use their own limits.

### Optional mesh-only front travel

Both final JimmyV mount presets passed hardware testing on the K2 Plus.
The optional extension was tested on the Plus only. K2 Pro hardware
validation remains open. The K2 Standard does not offer the extension.

JimmyV mounts use no Y-homing spacers. Each supported JimmyV preset offers a separate
mesh extension that defaults to **off**. Before enabling it, verify that the
installed toolhead and mount have clearance to nozzle **Y=-6 mm**.
Apply the Cartographer `cartographer-jimmyv-mesh-front-travel-v1` migration
before enabling it on an existing installation.

With confirmation, the picker writes the exact JimmyV profile and
`mesh_front_travel: 6` to `[k2_cartographer_scan_guard]` in `overrides.cfg`.
The mesh minimum becomes `5, 30` for legacy, `5, 6` for final/no-3DO, or
`5, 11` for final/3DO. Each mount uses the same model-specific maximum
with either front travel setting. Reapplying the same enabled preset keeps the confirmation;
answer **n** to disable it and restore that preset's original mesh minimum.
Stranula and Custom do not offer the extension and remove any prior opt-in.

The guard temporarily permits nozzle Y down to -6 only inside the actual
Cartographer **scan** mesh handler. This covers manual `BED_MESH_CALIBRATE`,
adaptive start-print scans, and scans created by `MESH_IF_NEEDED`. It uses
Creality's runtime setter for both Python and native motion boundaries; the
scan-path planner sees the same floor, preventing rounded turns below -6.
It does not change homing coordinates, Y=0, permanent jog/print limits, X,
rear Y, or Z limits. Non-scan methods do not receive extended travel.

Successful scans return to at least the ordinary front boundary before
restoring the captured limits. Errors/cancellation/disconnection restore the
limits without attempting recovery motion or marking disabled motors homed.
No general-purpose boundary-unlock command is provided. Runtime status
`k2_cartographer_scan_guard` publishes `mesh_front_active` and actual `y_limits`
for validation. If an aborted scan leaves the head at negative Y, do not
restart printing blindly; inspect the failure and return safely inside the
ordinary boundary after resolving it.

- Existing unrelated settings, including `[bed_mesh] probe_count`, are kept.
- The picker can be rerun at any time to switch profiles.
- Reapplying the active profile is a no-op unless a JimmyV profile still has
  the incompatible stock nozzle-camera extra installed.
- Every JimmyV profile locks out the stock nozzle-camera stream. Selecting
  one removes that managed extra, with recovery backups, without switching
  off the shared USB rail. The 3DO camera and enclosure camera are untouched.
- Before a change, `overrides.cfg` is backed up beside the file with a
  `.before-cartographer-offset-<timestamp>` suffix.
- After a successful change, only the two newest backups created by this
  installer are retained; older matching backups are deleted.
- If either stock `[stepper_y]` value cannot be read from `printer.cfg`, the
  installer exits without changing anything.

## Activation

After a standalone mount change, the picker automatically performs the protected
`FIRMWARE_RESTART` and waits for Klipper and K2 motor initialization before
returning. It refuses changes while printing or paused, or if Moonraker cannot
confirm an idle state. Cancel and no-change selections do not restart anything
unless incompatible stock-camera removal is needed.

During full Cartographer setup, activation is deferred to the workflow's one
final protected restart. If a restart fails, the saved settings remain on disk;
check Fluidd and power-cycle before homing. Reapplying those same saved settings
is a no-op, so use Maintenance's protected restart action to retry activation.
