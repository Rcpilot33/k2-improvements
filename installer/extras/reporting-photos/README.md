# Automatic reporting photos

On a K2 Plus running the verified 1.1.8.0 firmware, choose **Optional extras →
Camera → Automatic reporting photos** while idle. Confirm blocking and check
that the menu shows **BLOCKED**. Choose the same item again to restore
**FACTORY** behavior. No restart is needed.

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

The installer checks the camera helper and both firmware callers against
known file hashes. It refuses custom helpers or mismatched firmware. If
the menu shows **UNVERIFIED**, open the item to see the reason. A firmware
upgrade can replace the guard. Check again before printing after an upgrade.

The filter has been tested with a substitute camera. Physical printer
validation is still pending. During a print, check the creation times of
`samplePhoto_*.jpg`, `userActionPhoto_*.jpg` and `errorPhoto_*.jpg` under
`/mnt/UDISK/creality/gui/config`. No new reporting images should appear.
Firmware logs may show a failed capture when the guard rejects a request.
Check live viewing and any timelapse you use separately.
