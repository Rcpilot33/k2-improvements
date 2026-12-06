# 3DO nozzle camera controls

With the USB 3DO Nozzle Camera V2.5 connected, open **Optional extras → 11. 3DO nozzle camera controls**. Select **1. Install or update camera controls and video modes**, then **2. Add 3DO camera to Fluidd**. Refresh Fluidd after the installer's protected restart. The installer uses `v4l2-ctl` and USB ID `1bcf:0b31` to identify the camera on the external USB port or a shared hub.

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

**3DO Camera** provides light off, light while streaming, light always on, autofocus, manual focus, zoom and live status. **3DO Camera Tuning** provides automatic or manual exposure and white balance, brightness, contrast, saturation, hue, gamma, gain, sharpness and 50/60 Hz anti-flicker.

For example, run `NOZZLE_CAMERA_FOCUS VALUE=640` for manual focus or `NOZZLE_CAMERA_FOCUS_AUTO` to restore autofocus. Each numeric macro describes its accepted range. `NOZZLE_CAMERA_STATUS` reads current settings from the camera. Hardware settings may reset on reconnection.
