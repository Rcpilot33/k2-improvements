# Automatic reporting photos

On a K2 Plus running the verified 1.1.8.0 firmware, choose **Optional extras →
Camera → Automatic reporting photos** while idle. Confirm blocking and check
that the menu shows **BLOCKED**. To allow reporting photos again, select
the same item and confirm. The menu will show **ALLOWED**. No restart is needed.

The extra is off by default on both Cartographer and stock-probe printers.
Existing users get the menu through **Update installer / apply updates**.
Updates only verify an already installed guard. A previous update receipt or
camera optimization installation never enables blocking.

## What it covers

The guard declines two requests before Creality's camera helper takes a still.

| Request | Observed use |
| --- | --- |
| `ai_capture 0 key610_capture.bmp` | First-layer, periodic, pause/stop and completion reporting |
| `ai_capture 0 error_capture.bmp` | Touchscreen error reporting |

Other requests go to the original read-only helper under `/rom`. This leaves
the privacy agreement, cloud services, live video, timelapses, AI detection
and calibration settings unchanged. Those features can still use the camera.
The guard does not delete existing pictures, clear queued reports, or block
other telemetry. **Previously saved photos may still upload.**

## Verification and recovery

The menu identifies the active camera helper by its file hash. Opening the
item also verifies the factory helper and both firmware callers before
offering a change. The installer refuses custom helpers or mismatched
firmware. If the menu shows **UNVERIFIED**, open the item for a full check. A firmware
upgrade can replace the guard. Check again before printing after an upgrade.

The filter passed substitute-camera tests and physical printer testing on
K2 Plus firmware `1.1.8.0` on the `development` branch.
During a print, check the creation times of
`samplePhoto_*.jpg`, `userActionPhoto_*.jpg` and `errorPhoto_*.jpg` under
`/mnt/UDISK/creality/gui/config`. No new reporting images should appear.
Firmware logs may show a failed capture when the guard rejects a request.
Check live viewing and any timelapse you use separately.
