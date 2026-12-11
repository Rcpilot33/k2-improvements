# Cartographer bundled DFU recovery

This recovery path is only for a Cartographer that cannot be updated through
the normal USB/Katapult `flash.py` path.

It supports Cartographer V3 and V4 over USB. The user must select the hardware
manually because both versions appear as `0483:df11` in true STM32 DFU mode.

The bundled images contain Katapult and the USB application. Recovery offers the following versions.

- V3 6.1.0 Full or Lite (recommended recovery version)
- V3 5.1.0 Full or K1/Lite (legacy recovery)
- V4 6.2.0 Full or Lite (requires the normal audited plugin prerequisite)
- V4 6.0.0 Full or Lite (legacy recovery)

The V3 6.1.0 Full and Lite combined images match the bundled applications byte for byte after the 8 KiB bootloader. [Official V3 recovery images](https://github.com/Cartographer3D/cartographer_firmware/tree/11052abc7f84de45e3b0d3cd03b4831f61f490ae/firmware/v2-v3/combined-firmware/6.1.0)

The [upstream V4 6.2.0 combined images](https://github.com/Cartographer3D/cartographer_firmware/tree/38830da65feb3b96f8a49bea0b7010a19f644680/firmware/v4/combined-firmware/6.2.0)
contain the same application bytes as the normal 6.2.0 images after the
8 KiB Katapult bootloader. For V4.2 accelerometer support, recover to 6.2.0
first if needed, then select 6.3.0 in the normal flasher.

Each image is checksum-verified before writing. Recovery writes at
`0x08000000`; never use these combined images with Katapult.
After recovery restores communication, unplug/replug the probe or power-cycle
the printer and verify the running version. A V4 recovered to the desired
6.2.0 build does not need a second flash. Recalibrate Scan and Touch before printing.

```sh
sh /mnt/UDISK/root/k2-improvements/features/cartographer/firmware/dfu/recover.sh
```

The recovery writer is based on MicroPython/OpenMV's MIT-licensed `pydfu.py`.
It reuses the PyUSB package already bundled with `flash.py` and the K2's system
`/usr/lib/libusb-1.0.so.0`, so no additional executable or internet connection
is required.
