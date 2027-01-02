# KAMP Adaptive Purge

Replaces the fixed front-left purge line with a purge positioned near the
current print and inside the usable bed area.

This is useful when Cartographer mount offsets move `mesh_min` away from the
front or left edge. A fixed purge outside that mesh can drag the nozzle across
an uncorrected part of the bed.

## Requirements

KAMP needs all three of the following:

1. Slicer-generated `EXCLUDE_OBJECT_DEFINE` polygons. In Creality Print 7.x,
   enable **Exclude objects**; **Label objects** alone does not emit the
   required polygons. OrcaSlicer exposes this as **Label objects** or
   **Use exclude_object**, depending on the version.
2. `LINE_PURGE` in the machine-start G-code instead of the fixed purge moves.
3. A blocking `M109` before `LINE_PURGE` so the nozzle reaches printing
   temperature first.

Without those polygons, KAMP cannot determine the print boundary. By default,
the K2 boundary guard prints a warning and safely skips the purge. Users may
explicitly enable the preserved stock-style purge fallback described below.

## Install

Use **Optional extras -> KAMP adaptive purge**. The installer adds:

- the KAMP repository under `/mnt/UDISK/root`;
- a validated K2-compatible regular-file copy of upstream `Line_Purge.cfg`
  (intentionally not a symlink);
- K2-specific settings;
- automatic complete first-layer footprint detection;
- `[exclude_object]` when it is not already configured; and
- optional firmware retraction when selected.

During an interactive install, the installer displays the KAMP
settings and lets you keep or change them. User selections are written to the
later-loaded `custom/overrides.cfg`; reinstalling or updating KAMP refreshes
the maintained defaults without replacing those selections. Reopen
**Optional extras -> KAMP adaptive purge -> Review/change settings** to adjust
them later without reinstalling KAMP.

It intentionally does not install KAMP Smart Park or Adaptive Meshing. The
project's `START_PRINT` and Cartographer flow already provide those functions.

The installed `Line_Purge.cfg` makes five compatibility corrections to the
upstream macro:

1. `G10` and `G11` are quoted when stored as Jinja strings for firmware
   retraction.
2. KAMP restores its own final retract after the short string-breaking move.
   The slicer can then perform its normal retract, travel to the object, and
   unretract immediately before the first extrusion without carrying an extra
   KAMP retraction into the first wall.
3. The purge line and its additional 10 mm string-breaking move are kept
   inside the intersection of the configured machine envelope and the active
   bed mesh. The macro tries the front, left, rear, and right sides of the
   print in that order. It warns and skips the adaptive purge if object
   geometry is missing, settings are invalid, or axes are not homed. If no
   corridor exists, it tries the front-center fallback described below.
4. Actual first-layer extrusion is added to the occupied boundary before the
   purge location is selected. This covers brims, skirts, supports, models,
   and prime towers, even without exclude-object geometry.
5. If a CFS wipe leaves Y just outside the normal travel limit, the first
   purge motion moves straight to 2 mm inside that limit before traveling to
   the selected purge start. The travel feed rate is set on that move rather
   than on a feed-only `G0`, which would check the still-out-of-range position.

Creality Print's **Prime tower -> No sparse layers (beta)** option is not
supported by the adaptive mesh workflow. It can delay the tower until a color change, then
command the bed back to first-layer height while a tall model is already on
it, potentially driving the model into the toolhead or X rail. When an enabled
prime tower and that setting are both present, the printer-side
`START_PRINT` preflight rejects the file before printer preparation with
instructions to disable the option and reslice. Merely retaining the setting
in a profile does not block a file that contains no prime tower. KAMP also
checks again before purge as defense in depth.

The console reports when the selected G-code is being scanned. While that
scan runs, the printer holds the nozzle at 140 C and the bed (and chamber,
when requested) at the sliced `START_PRINT` preheat targets. A safety
rejection turns the heaters off and retains Klipper's failed-print state so
Creality Print and configured notifications clearly report the failure.

The scan runs in a background worker and `START_PRINT` waits cooperatively for
it. It stops at the second layer marker, and selecting a different file cancels
obsolete work. The console reports elapsed time and the final requested mesh;
`klippy.log` records move count, bounds, file size, and elapsed time.
See the shared [prime-tower scanner guide](../../../features/prime_tower/README.md)
for its failure and timeout behavior.

The same printer-side footprint is consumed by Cartographer adaptive meshing
when Cartographer is installed. No slicer variable or extra setup choice is
required beyond the normal object polygons already required by KAMP. The
managed `START_PRINT` also enlarges the adaptive margin to contain the chosen
purge margin, the 0.5 mm boundary inset, and a small rounding-safe slack.

## Automatic front-center fallback

When a known print footprint leaves no adaptive purge corridor (for example,
a 350 x 350 mm first-layer test), KAMP automatically tries the CP 7.3-style
front-center purge at Y=-1, from X150 to X200, followed by its wipe to X205.
It uses the stock 0.3 mm line height and Z0 wipe, KAMP `flow_rate` for the
speed calculations, and `tip_distance` for any initial filament advance.
It restores the incoming G-code modes and extrusion origin afterward.

The complete path must fit configured X150..205, Y=-1, Z0..3 travel. If Y=-1
is unavailable (including Cartographer configurations with Y minimum -0.4),
it reports that the purge was skipped and lets the print continue. It does
not widen travel limits. Invalid settings, a cold nozzle, insufficient
extrusion allowance, or a footprint extending below Y0 also skip this purge.
This line can be outside the active mesh; the console reports that explicitly.
Normal adaptive purge placement remains the first choice.

## Optional stock-purge fallback

`variable_stock_purge_fallback` controls what happens only when the slicer
provides no `EXCLUDE_OBJECT_DEFINE` geometry:

- `0` (default): warn and skip the purge;
- `1`: warn and run the original front-left, L-shaped stock-style purge at a
  conservative fixed speed.

The installer exposes this as **Stock purge if object data is missing (0/1)**
under **Review/change settings** and preserves it in `custom/overrides.cfg`.
The fallback cannot know where an unlabeled print is located and its X0/Y0
path may be outside an active mesh, so every use prints an explicit warning.
It is never used for a known full-bed/no-safe-corridor condition, invalid
settings, unhomed axes, or a path outside the configured machine limits.

The upstream checkout remains unchanged and can still fast-forward normally.
The installer intentionally copies and patches `Line_Purge.cfg` into
`custom/`; it does not symlink the live macro back to the upstream checkout.
This preserves the tested K2-specific `UNRETRACT` handoff while allowing the
upstream repository to update independently. If the upstream macro structure
changes, installation stops instead of silently installing an unverified
patch.

## Slicer setup

For a K2 Pro, choose a [Creality Print](./slicer-templates/README.md#k2-pro-creality-print) or [OrcaSlicer](./slicer-templates/README.md#k2-pro-orcaslicer) template.
The table below lists the K2 Plus templates. Choose the file that matches the features enabled in your printer profile.

| Template | Material | Plate selection | KAMP purge |
|---|---|---|---|
| [`creality-start-material-only.gcode`](./slicer-templates/k2-plus/creality-start-material-only.gcode) | Yes | No; uses `default` | No |
| [`creality-start-material-surface-profiles.gcode`](./slicer-templates/k2-plus/creality-start-material-surface-profiles.gcode) | Yes | Yes | No |
| [`creality-start-material-kamp.gcode`](./slicer-templates/k2-plus/creality-start-material-kamp.gcode) | Yes | No; uses `default` | Yes |
| [`creality-start-material-surface-profiles-kamp.gcode`](./slicer-templates/k2-plus/creality-start-material-surface-profiles-kamp.gcode) | Yes | Yes | Yes |
| [`orca-start-material-only.gcode`](./slicer-templates/k2-plus/orca-start-material-only.gcode) | Yes | No | No |
| [`orca-start-material-kamp.gcode`](./slicer-templates/k2-plus/orca-start-material-kamp.gcode) | Yes | No | Yes |
| [`orca-start-material-surface-profiles.gcode`](./slicer-templates/k2-plus/orca-start-material-surface-profiles.gcode) | Yes | Yes | No |
| [`orca-start-material-surface-profiles-kamp.gcode`](./slicer-templates/k2-plus/orca-start-material-surface-profiles-kamp.gcode) | Yes | Yes | Yes |

All four Creality Print variants passed printer testing on firmware `1.1.5.5`.
The six Orca 2.4.2 plate names were verified from exported files. Standard,
KAMP, enabled stock-purge fallback, and the `high_temp` print path were tested
on the printer. The slicer picker, plate selectors and plate mappings passed
printer testing with all plates on hand. The plate workflow uses `SURFACE=`
independently of the selected purge method.

In the slicer:

1. If using Creality Print 7.x with a KAMP template, enable **Exclude
   objects** under Process settings -> Others. Do not rely on **Label
   objects** alone. In OrcaSlicer, enable **Label objects** or **Use
   exclude_object**.
2. Open the printer profile's **Machine start G-code** setting.
3. Replace the complete block with the appropriate supplied template.
4. Save the printer profile and slice a test object.

The material-only and KAMP-only templates omit `SURFACE=`, causing the
Cartographer wrapper to load `default` on each print or the optional stock
PR Touch plate-aware workflow to retain its temperature-only mesh name. See the
[template notes](./slicer-templates/README.md) for details and verification.

## Verify before printing

Inspect the sliced G-code and confirm it contains:

- one or more `EXCLUDE_OBJECT_DEFINE` lines; and
- `LINE_PURGE` after an `M109` temperature wait.

From a shell, this command can help:

```sh
grep -E "EXCLUDE_OBJECT_DEFINE|M109|LINE_PURGE" sliced.gcode
```

If `EXCLUDE_OBJECT_DEFINE` is missing, the slicer's exclude-object output is
not active. If `LINE_PURGE` is missing, the wrong printer profile or
start-G-code block was used.

To verify that the installed macro is the K2-compatible patched copy:

```sh
grep -nE "set (RETRACT|UNRETRACT)|balance LINE_PURGE|boundary safety" \
  /mnt/UDISK/printer_data/config/custom/Line_Purge.cfg
```

The output should show quoted `G10`/`G11` firmware-retraction strings when that
mode is enabled, the balancing `UNRETRACT` handoff lines, and the boundary
safety decisions.

## Tuning

Use **Optional extras -> KAMP adaptive purge -> Review/change settings**.
Maintained defaults remain in `custom/kamp_settings.cfg`; effective user
selections are stored in `custom/overrides.cfg` so they survive reinstalls.

| Variable | Default | Purpose |
|---|---:|---|
| `variable_verbose_enable` | `True` | Print purge decisions in the console |
| `variable_stock_purge_fallback` | `0` | Use stock-style purge only when object geometry is missing |
| `variable_purge_height` | `0.4` | Purge Z height |
| `variable_tip_distance` | `0` | Filament-tip distance before purging |
| `variable_purge_margin` | `10` | Positive distance from the print boundary |
| `variable_purge_amount` | `25` | Filament length purged |
| `variable_flow_rate` | `12` | Purge flow in mm3/s |

The boundary guard includes the complete purge and string-break path when
choosing a location. A full-bed print, an excessively large purge amount, or a
large margin can leave no valid corridor; in that case it tries the automatic
front-center fallback, skipping it if that path cannot be used safely.

With Cartographer, `START_PRINT` automatically expands the adaptive mesh to at
least `variable_purge_margin + 0.5mm`. The extra 0.5mm matches the purge
boundary inset, so changing the purge margin does not silently place the line
just outside the active mesh. Physical mesh and machine limits still take
precedence near the edges of the bed.

## Activation

The standalone interactive installer shows all post-install instructions and
then waits at **Press Enter to reload Klippy and perform the protected firmware
restart and activate KAMP**. Press Enter and wait for the complete code reload
and K2 startup sequence before the next `G28`. The prompt warns that the
printer must be idle because the restart stops an active print. A
non-interactive standalone install performs the same restart automatically.
Full setup workflows defer this operation and perform one protected restart
after all selected components are installed.

Review/change settings performs the protected firmware restart after its own
Enter prompt; it does not reload the Klippy host because no Python module is
changed. If a protected restart reports an error, power-cycle the printer
before homing.

## Credit

KAMP is maintained by Kyle Isom in
[Klipper-Adaptive-Meshing-Purging](https://github.com/kyleisah/Klipper-Adaptive-Meshing-Purging).
This repository provides the K2 Plus and K2 Pro installer, settings, and slicer templates.
