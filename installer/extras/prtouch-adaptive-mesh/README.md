# Fresh PR Touch mesh for every print

This experimental extra works with the managed stock-probe `START_PRINT` on
K2 Plus, Pro and [K2 Standard 1.1.8.3](../../../K2-STANDARD.md#experimental-pr-touch-adaptive-mesh).
Standard support is limited to board `CR0CN200400C10`, structure `0`.
Physical testing on the Standard is pending.
Keep a [matching full default mesh](../../../features/macros/bed_mesh/README.md#stock-pr-touch-prerequisite)
for native homing. Test the first print under supervision.

## Install and switch modes

Run **Update installer / apply updates** on existing installations. Select
**Optional extras → Adaptive mesh every print (PR Touch)** while idle.
Installation starts in adaptive mode and performs a protected restart.
The installer checks the model, stock probe and Klipper calibration modules.
It uses the shared first-layer scanner and leaves KAMP purge optional.

Refresh Fluidd and open the **PR Touch Mesh** group. Choose **Adaptive** or
**Saved** directly, or **Toggle** to switch modes. **Status** reports the
current selection even during a print. The three controls that change modes
are disabled during printing. Selecting a mode does not start probing.
The selection persists in `custom/prtouch_mesh_mode.json` across restarts and
is included in OTA settings.

Existing users of this extra receive the buttons through **Update installer /
apply updates** with migration `prtouch-adaptive-mesh-v4`. It keeps the selected
mode. The parameterized `PR_TOUCH_MESH_MODE` command remains available in the
console.

| Button | Command | Effect |
| --- | --- | --- |
| Adaptive | `PR_TOUCH_MESH_ADAPTIVE` | Probe a fresh area for every print |
| Saved | `PR_TOUCH_MESH_SAVED` | Resume the temperature and optional plate profile workflow |
| Toggle | `PR_TOUCH_MESH_TOGGLE` | Switch modes |
| Status | `PR_TOUCH_MESH_STATUS` | Report the current mode |

## What to expect

After temperature waits, adaptive mode uses the longer of the configured
machine and mesh soaks once. The mesh soak defaults to five minutes.
An explicit `START_PRINT SOAK_TIME` overrides that wait. The Plus performs
Z tilt adjustment, cleans the nozzle and homes Z again before probing.
The single-Z Pro and Standard use native final Z homing without tilt.
The Standard uses the chamber fan and skips chamber heating.

The shared KAMP scanner finds the outermost first-layer extrusion moves,
including brims, skirts, supports and first-layer prime towers. It excludes
startup purge moves. The mesh helper combines this footprint with the slicer's
object polygons and limits probing to the configured bed area. The margin
is at least 5 mm, or the KAMP purge margin plus 1.5 mm if larger.

Creality's PR Touch spiral needs the same odd point count on both axes.
Even a rectangular print area uses a square grid of samples. The temporary
count applies only during probing and leaves the full grid in the printer
configuration unchanged. If geometry is unavailable
or a fixed reference index requires the full grid, the printer warns and uses
a temporary full-bed mesh. The existing unsafe tower check still stops a print.

Both adaptive results stay in memory. Neither adds a profile to
`SAVE_CONFIG` or replaces a saved mesh. Manual calibration and saving still
work normally. Global and material Z offsets and the configured purge routine
continue to apply. Switching back to saved mode can create a missing profile
as usual.
