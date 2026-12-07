# 3DO nozzle camera controls

With the USB 3DO Nozzle Camera V2.5 connected, open **Optional extras → 11. 3DO nozzle camera controls**. Select **1. Install or update camera controls and video modes**, then **2. Add 3DO camera to Fluidd**. Refresh Fluidd after the installer's protected restart. The installer uses `v4l2-ctl` and USB ID `1bcf:0b31` to identify the camera on the external USB port or a shared hub.

Once the controls are installed, the installer can refresh them even while the camera is disconnected or in DFU mode. Streaming and camera controls require the camera to return to normal video mode.

## Watching a print

Open **Cameras → 3DO Nozzle Camera** in Fluidd. In the **3DO Camera** macro group, **Video Mode** toggles between Manual and Auto. The console reports your selection, and the printer remembers it across restarts.

| Mode | Stream behavior |
| --- | --- |
| Manual (default) | Press **Start Video** and **Stop Video**. The stream starts off after a Klipper restart. |
| Auto | Klipper starts the stream when a print begins, keeps it running while paused, and stops it when the print finishes, is cancelled, or errors. |

Switching to Auto applies the current print state immediately. Switching to Manual leaves a running stream on until you press **Stop Video**. **Status** reports the selected mode and whether the stream process is running. To select a mode explicitly, use `NOZZLE_CAMERA_VIDEO_MODE MODE=AUTO` or `MODE=MANUAL`.

An independent OpenWrt service runs µStreamer with one worker at 1280×720 and requests 25 fps. The installer downloads and checksum-verifies the [ARM binary used by JimmyV](https://github.com/Jimmy8881/k2-nozzlecam/tree/43755a85c10f34b73084310fd50d91179d81600d). Klipper requests the stream when needed. OpenWrt starts the video process and retries camera discovery if it exits. Fluidd uses `http://PRINTER_IP:8082/stream` for live video and `/snapshot` on the same port for stills. Updating the extra refreshes an existing installer-managed camera entry.

Stop any earlier terminal preview with Ctrl+C before starting the managed stream. Option **3. Remove 3DO camera from Fluidd** removes the installer-created dashboard entry. Use **Manual → Stop Video** to turn off streaming.

## Camera controls

Press **3DO Camera → Reset to Defaults** to restore the factory settings reported by the connected camera, including 1× zoom, automatic focus, exposure and white balance, LED mode, and anti-flicker. The camera must be in normal video mode. Manual/Auto print streaming is a separate setting.

**3DO Camera** provides light off, light while streaming, light always on, autofocus, manual focus, zoom and live status. **3DO Camera Tuning** provides automatic or manual exposure and white balance, brightness, contrast, saturation, hue, gamma, gain, sharpness and 50/60 Hz anti-flicker.

Click a numeric control to apply its default. **Zoom** defaults to 200 (2×). The tuning controls and manual focus use the camera’s factory values. To choose a value, click the arrow beside the button, edit **Value**, and click **Send**. For example, enter 100 for the original zoom or 640 for manual focus. **Focus Auto** restores autofocus. **Status** reads the current camera settings. Hardware settings may reset on reconnection.
