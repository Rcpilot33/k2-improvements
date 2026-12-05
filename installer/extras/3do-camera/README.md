# 3DO nozzle camera controls

On a printer with the USB 3DO Nozzle Camera V2.5 attached, choose **Optional extras → 11. 3DO nozzle camera controls**. The installer needs `v4l2-ctl` and identifies the camera by USB ID `1bcf:0b31`. It supports the external USB port and a shared hub. Refresh Fluidd after the installer's protected restart.

**3DO Camera** provides light off, light while streaming, light always on, autofocus, manual focus, zoom and live status. **3DO Camera Tuning** provides automatic or manual exposure and white balance, brightness, contrast, saturation, hue, gamma, gain, sharpness and 50/60 Hz anti-flicker.

For example, run `NOZZLE_CAMERA_FOCUS VALUE=640` for manual focus or `NOZZLE_CAMERA_FOCUS_AUTO` to restore autofocus. Each numeric macro describes its accepted range. `NOZZLE_CAMERA_STATUS` reads current settings from the camera. Settings apply to the connected device and may reset on reconnection. Viewing live video requires a separately configured camera stream.
