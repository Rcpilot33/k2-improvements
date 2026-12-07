"""Control the USB 3DO Nozzle Camera V2.5 using its Linux V4L2 interface."""

import os
from pathlib import Path
import re
import subprocess
import sys


CONTROLS = {
    "zoom": ("zoom_absolute", 100, 300),
    "focus": ("focus_absolute", 0, 900),
    "exposure": ("exposure_absolute", 10, 2500),
    "white_balance": ("white_balance_temperature", 2800, 6500),
    "brightness": ("brightness", 0, 255),
    "contrast": ("contrast", 0, 255),
    "saturation": ("saturation", 0, 100),
    "hue": ("hue", -180, 180),
    "gamma": ("gamma", 90, 150),
    "gain": ("gain", 0, 480),
    "sharpness": ("sharpness", 0, 7),
}
AUTO = {
    # Control name, auto mode, manual mode
    "focus": ("focus_auto", 1, 0),
    "exposure": ("exposure_auto", 3, 1),
    "white_balance": ("white_balance_temperature_auto", 1, 0),
}
MODES = {
    "light": ("backlight_compensation", {"off": 0, "stream": 1, "on": 2}),
    "flicker": ("power_line_frequency", {"off": 0, "50": 1, "60": 2}),
}


def camera_node(video_class=Path("/sys/class/video4linux")):
    matches = []
    for entry in video_class.glob("video*"):
        try:
            if (entry / "index").read_text().strip() != "0":
                continue
            for parent in entry.resolve().parents:
                if (parent / "idVendor").is_file():
                    if ((parent / "idVendor").read_text().strip().lower() == "1bcf"
                            and (parent / "idProduct").read_text().strip().lower() == "0b31"):
                        matches.append(entry)
                    break
        except FileNotFoundError:
            continue  # A USB device may disappear during enumeration.
    if len(matches) != 1:
        raise ValueError("Expected one 3DO Nozzle Camera V2.5, found %d" % len(matches))
    return matches[0]


def settings(action, value):
    if action in MODES:
        name, choices = MODES[action]
        if value not in choices:
            raise ValueError("%s accepts %s" % (action, ", ".join(choices)))
        return [(name, choices[value])]
    if action not in CONTROLS:
        raise ValueError("Unknown camera control: %s" % action)
    if value == "auto" and action in AUTO:
        name, auto, _ = AUTO[action]
        return [(name, auto)]
    name, low, high = CONTROLS[action]
    try:
        number = int(value)
    except ValueError:
        number = low - 1
    if not low <= number <= high:
        raise ValueError("%s requires an integer from %d to %d" % (action, low, high))
    changes = []
    if action in AUTO:
        mode, _, manual = AUTO[action]
        changes.append((mode, manual))
    return changes + [(name, number)]


def v4l2(fd, *args, capture_output=False):
    return subprocess.run(
        ["v4l2-ctl", "-d", "/proc/self/fd/%d" % fd, *args],
        pass_fds=(fd,), check=True, stdout=subprocess.PIPE if capture_output else None)


def reset_defaults(fd):
    # Only reset image controls. Read the defaults advertised by this camera.
    listing = v4l2(fd, "--list-ctrls", capture_output=True).stdout.decode()
    defaults = dict(re.findall(
        r"^\s*(\w+)\s+0x[0-9a-fA-F]+\s+\([^)]*\)\s*:[^\n]*?\bdefault=(-?\d+)",
        listing, re.MULTILINE))
    image_controls = [control for control, _, _ in CONTROLS.values()]
    image_controls.extend(control for control, _ in MODES.values())
    image_controls.extend(("pan_absolute", "tilt_absolute"))
    auto_controls = [control for control, _, _ in AUTO.values()]
    missing = [name for name in image_controls + auto_controls if name not in defaults]
    if missing:
        raise ValueError("Camera did not report defaults for " + ", ".join(missing))

    # Focus, exposure and white balance only accept manual values in manual mode.
    try:
        v4l2(fd, "--set-ctrl", ",".join("%s=%d" % (name, manual)
                                      for name, _, manual in AUTO.values()))
        v4l2(fd, "--set-ctrl", ",".join(name + "=" + defaults[name] for name in image_controls))
    finally:
        v4l2(fd, "--set-ctrl", ",".join(name + "=" + defaults[name] for name in auto_controls))
    print("3DO camera image controls restored to factory defaults.")


def run(args):
    if args == ["serve"]:
        binary = "/mnt/UDISK/bin/k2-ustreamer"
        device = "/dev/" + camera_node().name
        # procd owns this PID. On a device error it reruns discovery, since
        # the same camera may enumerate under a different video node.
        os.execv(binary, [binary, "--device=" + device, "--format=mjpeg",
                          "--resolution=1280x720", "--desired-fps=25", "--workers=1",
                          "--host=0.0.0.0", "--port=8082", "--allow-origin=*",
                          "--exit-on-device-error"])
        return
    elif args == ["status"]:
        commands = [["--list-ctrls-menus"]]
    elif args == ["reset"]:
        commands = []
    elif args == ["device"]:
        print("/dev/" + camera_node().name)
        return
    elif len(args) == 2:
        commands = [["--set-ctrl", "%s=%d" % change] for change in settings(*args)]
    else:
        raise ValueError("Specify status, device, reset, or a control and its value")
    node = camera_node()
    expected = node.resolve(strict=True)
    # Keep this device open across mode/value writes, including during a USB replug.
    fd = os.open("/dev/" + node.name, os.O_RDWR)
    try:
        if camera_node().resolve(strict=True) != expected:
            raise ValueError("3DO camera changed during device selection. Retry the command.")
        if args == ["reset"]:
            return reset_defaults(fd)
        for command in commands:
            v4l2(fd, *command)
    finally:
        os.close(fd)


if __name__ == "__main__":
    try:
        run(sys.argv[1:])
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        sys.exit("3DO camera: %s" % exc)
