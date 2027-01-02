# Fresh PR Touch mesh for every print

This experimental extra works with the managed stock-probe `START_PRINT` on
K2 Plus and Pro on this branch. Keep a [matching full default mesh](../../../features/macros/bed_mesh/README.md#stock-pr-touch-prerequisite)
for native homing. Test the first print under supervision.

## Install and switch modes

Run **Update installer / apply updates** on existing installations. Select
**Optional extras → Adaptive mesh every print (PR Touch)** while idle.
Installation starts in adaptive mode and performs a protected restart.
The installer checks the model, stock probe and Klipper calibration modules.
It uses the shared first-layer scanner and leaves KAMP purge optional.

Use these macros in Fluidd between prints. The selection persists in
`custom/prtouch_mesh_mode.json` across restarts and is included in OTA settings.

| Command | Effect |
| --- | --- |
| `PR_TOUCH_MESH_MODE` | Report the current mode |
| `PR_TOUCH_MESH_TOGGLE` | Switch modes |
| `PR_TOUCH_MESH_MODE MODE=SAVED` | Resume the normal temperature and optional plate profile workflow |
| `PR_TOUCH_MESH_MODE MODE=ADAPTIVE` | Probe a fresh area for every print |

## What to expect

After temperature waits, adaptive mode uses the longer of the configured
machine and mesh soaks once. The mesh soak defaults to five minutes.
An explicit `START_PRINT SOAK_TIME` overrides that wait. The Plus performs
Z tilt adjustment, cleans the nozzle and homes Z again before probing.
The single-Z Pro uses its native final Z home without tilt.

The mesh covers the scanned first layer and available slicer object polygons
within the configured probe limits. It allows at least 5 mm of margin and
accounts for the KAMP purge margin when installed. If geometry is unavailable
or a fixed reference index requires the full grid, the printer warns and uses
a temporary full-bed mesh. The existing unsafe tower check still stops a print.

Both adaptive results stay in memory. Neither adds a profile to
`SAVE_CONFIG` or replaces a saved mesh. Manual calibration and saving still
work normally. Global and material Z offsets and the configured purge routine
continue to apply. Switching back to saved mode can create a missing profile
as usual.
