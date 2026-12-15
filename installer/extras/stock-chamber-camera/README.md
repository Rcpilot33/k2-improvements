# Stock Chamber Camera Optimization

Choose **Optional extras > 12. Stock Chamber Camera Optimization**. This experimental K2 Plus extra runs continuously through viewing and printing. It can start after a power cycle. There is no two-minute limit on the installed service.

The normal Fluidd camera registration and WebRTC endpoint stay in place. The extra does not change Klipper, Moonraker, nozzle cameras or the printer configuration. It works independently of the stock probe or Cartographer selection. The menu is hidden on K2 Pro.

**Hardware testing is pending.** Frame delivery to the camera application does not prove live playback, correct AI detection, saved timelapse or a production CPU improvement. Until those are checked, supervise prints directly and do not rely on the camera for monitoring.

## Test procedure

1. Leave the printer idle with all heater targets off. Close Fluidd, Orca and Creality Print. Keep SSH open. Select **View camera performance** for a five-second stock reference.
2. Select **Camera diagnostics and last error**. Look for **Adapter self-test passed** before enabling pacing. With the stock camera healthy, printer idle and viewers closed, this checks the current installer adapter against the printer's own system library. A private RAM file and socket stand in for the camera. Stock video stays running. The previous error for this boot may still appear above the current result.
3. Select **Install or update optimization**. The service repeats the adapter check before releasing the camera. If this check fails, it leaves stock capture running. A successful handoff briefly interrupts chamber video, AI and timelapse. Activation requires a single WebRTC listener and at least 60 frame transfers to the stock camera application. The installer enables startup only after this check. Expect **Continuous pacing**.
4. Select **View camera performance** again. This reads counters without changing the stream. Compare frame rate, USB requests, interrupts, host CPU, available memory and Klipper and Moonraker CPU with the same viewers and display screen.
5. Verify live motion. Power-cycle the idle printer with the Orca Device page open and let it reconnect. Leave the heaters off. After startup, use option 4 to confirm **Pacing service running (boot)** and a single WebRTC process. Use option 2 to confirm advancing paced frames. Avoid option 1 during this check because it can start pacing manually. Verify live motion again and reopen the viewer if needed. Test a supervised print only after confirming video and recovery. Check the actual recording and AI behavior separately.
6. To disable and uninstall, use option 3 as described below.

## Recover from the menu

During startup the service waits for a firmware WebRTC listener before launching a fallback. If both start together, the service checks printer readiness and both listeners, closes only the fallback it launched, and verifies the remaining listener twice. If ownership is unclear or the remaining process changes, activation stops and the service attempts stock recovery. Close dashboards and viewers while updating. A pending update can be retried through **Update installer / apply updates** once stock recovery is clear.

If diagnostics report a permission error reading `/proc/<pid>/exe`, pacing stopped during a process identity check. The service retries the full scan after 20 ms and again after 80 ms. If access remains denied it stops and attempts stock recovery. Check the recovery state and stock frame count before retrying. Existing installations receive this change through **Update installer / apply updates**.

1. Leave the printer idle with heater targets off. Close all dashboards and camera viewers. Leave the installer open.
2. Under **Optional extras > 12**, select **4. Camera diagnostics and last error**. This checks service and listener state without changing anything. Look for a running process and its PID, or a stopped service with its exit code. During startup, keep viewers closed and check again after the storage and printer checks finish. Startup and recovery errors from this version are kept separately until the next start or reboot. Previous versions may have lost the original error.
3. Select **3. Recover stock video and remove pacing**. Confirm once. An absent pacing service is normal after a failed start. The installer can still restore the stock driver and remove a verified idle duplicate listener. It checks that one managed listener remains stable and stock frames advance before clearing pending recovery and removing the managed package.
4. Reopen Fluidd and check for live motion. If recovery remains pending, use option 4 to check the reason. For a busy printer or connected viewer, clear that condition and retry option 3. If the camera identity or listener ownership cannot be verified, leave pacing off and save the diagnostics for review. Do not guess which process to stop or start a print while recovery is uncertain.

The installer recognizes a duplicate recorded during capture. If the recovery record confirms there were no listeners immediately before the driver was restored, the installer can also identify a duplicate that started during the restart, even before the camera application. It verifies the stock PID files, process identities, startup order and idle sockets again before acting. Older device-only records still require the extra listener to start after the camera application. A changed device, unexpected process, active viewer or ambiguous timing blocks duplicate removal.

## How it works

The installer requires F008, the stock STD-9613V2 on USB 3-1 with firmware 20240727V003, known camera binaries and hotplug scripts, ARM hard-float support and the verified H.264 1080p15 bulk mode. A pending camera firmware change or unfamiliar setup blocks activation.

At boot, OpenWrt starts a separate process that waits up to 60 seconds for `/mnt/UDISK` to mount and the camera package to become readable. Other startup tasks continue during the wait. A timeout leaves stock capture alone and records the reason for option 4. Once storage is ready, the camera service waits up to 150 seconds for an eligible idle printer with heater targets off and healthy Klipper and Moonraker services. If these conditions are unavailable, it leaves stock capture in place. Use the install option when idle to retry. Active capture does not poll the printer or stop when a print starts.

**Automatic startup accepts connected dashboards and live viewers.** Switching from stock capture restarts chamber video. A viewer that connected early may need to be reopened. The service still verifies process ownership and exactly one distinct TCP listener on port 8000 for each expected WebRTC process. At boot the same process can also listen on other ports. Those sockets, established connections and UDP streams cannot substitute for the port 8000 listener. Manual installation, updates and stock recovery still require closed dashboards and viewers.

The reader releases the stock UVC binding only for this device, negotiates the stock mode and paces bulk reads. The unchanged cam_app runs with a private V4L2 adapter. Three 1 MiB buffers in a private RAM-backed directory are mapped by cam_app. It requests frames through a local socket. No video is written to persistent storage by the adapter. The regular camera application still handles its own outputs. The adapter is loaded only for this child process. No system loader settings, kernel files or vendor scripts are changed.

The USB reader keeps camera timestamps, frame IDs and queue depth under continuous checks. At 15 fps, an unexplained host gap of about 113 to 180 ms triggers an immediate queue check. The reader must catch up within the next two frames. It stops for a longer gap, repeated unexplained delays within 15 frames, missing camera timestamps, lost frames or excessive backlog. Process checks and status updates run separately from frame delivery. **View camera performance** reports the running late-frame count, longest host gap and slowest delivery to cam_app.

Continuous pacing schedules each read from the previous deadline. A single late read no longer shifts every following deadline. The reader aims about 65 microseconds early per frame at 15 fps and uses the last empty response between frames to correct the schedule by up to 2 ms. If eight consecutive reads still start more than 4 ms late, it moves the schedule forward by 1 ms. Each complete frame advances the schedule once, including frames read during a queue check.

When a queue check finds a frame early and the queue empties, the reader checks again within one frame period (about 67 ms). If the next frame is already available, the schedule moves forward to match it. If frames arrive in pairs, the short interval inside a pair can make the next gap look long. The reader counts that gap separately only when the early read explains it, an empty response confirms the camera was idle within the last 20 ms, and the next frame arrives within 20 ms of its original deadline. Each early read can explain only one gap.

Option 2 reports early queue reads and paired gaps with idle responses. It also shows how often the reader adjusted for empty responses and sustained delays, the largest read delay relative to the schedule, and the peak number of extra frames seen in a queue check. Adjustment counts can increase during normal operation. On a timing failure, option 4 includes up to eight recent frames in order, oldest first. Each group shows the read offset, camera clock skew and previous delivery time in milliseconds, followed by the camera timestamp step in microseconds, empty responses and extra frames queued. The history contains timing and counts only.

Existing compatible installations receive the reader through **Update installer / apply updates**. An unselected extra stays uninstalled, and an installed package with automatic startup disabled stays disabled. If recovery is pending, follow **Recover from the menu** first. After removal, select option 1 to opt back in when idle.

The reader checks for queued frames periodically and after a late read. During a routine check, a second frame is allowed only when its first payload arrives at least one full frame interval after the check began.

After an isolated late read, continuous pacing can also accept two frames in quick succession. Both frames must have valid consecutive timestamps and alternating frame IDs. At 15 fps the second frame must start between 180 ms and just under 247 ms after the last on-time frame, with less than 20 ms of clock skew. A third queued frame before an empty response still stops pacing. Option 2 reports rapid recoveries separately from checks spanning a full frame interval. Option 4 reports timing details if the queue limit stops pacing.

On the verified STD-9613V2, an empty 12-byte header can toggle the frame ID after a run of full 5120-byte USB payloads with the same camera timestamp. Continuous capture holds that frame until the original frame resumes or a data packet confirms the new ID and the next timestamp. It stops on ambiguous or late confirmation. **View camera performance** counts boundaries confirmed this way. A smooth picture alone cannot confirm pacing because stock video can resume after a service failure. If the menu shows recovery pending, check option 4 before retrying.

The service reuses a single automatically restarted WebRTC listener or starts a supervised one if absent. A stream error, lost consumer or changed listener triggers stock rebind. A separate helper attempts rebind on unexpected worker exit. No automatic restart loop runs during a print. A busy viewer, ambiguous listener ownership, device replacement or a failed stock restart can require manual recovery. A verified duplicate is retired only when idle with viewers disconnected.

## Updates

**Update installer / apply updates** delivers the recovery menu even if an earlier installation failed. Reopen the installer after the update. If recovery is pending, use option 3 before attempting a new installation. Automatic package refresh waits for recovery to finish and only applies to compatible managed installations. The boot update replaces the previous managed startup script even if the camera package is already current. It preserves whether continuous operation was enabled. A diagnostic-only installation requires explicit activation in Optional extras. A camera-only refresh does not request a printer restart. The service, when enabled, may briefly interrupt video. Incomplete verification leaves the update pending. Modified or unrelated files are preserved.

## Development

The verified K2 Plus ARM glibc 2.29 expects version 3 of the file status interface. The adapter checks both the inherited buffer file and the reopened handle. The self-test exercises initialization, format selection, buffer setup, a single simulated frame request and shutdown. It does not establish that cam_app or the WebRTC viewer can display video.

The installed package is /mnt/UDISK/bin/k2-chamber-pacing.pyz. The service uses /etc/init.d/k2-chamber-pacing and /etc/rc.d/S99k2-chamber-pacing. Runtime state is boot-local. The original bounded reader and PC decoder remain available for development independently of the menu.

Build capture.so from this directory with Zig 0.13.0. The linker map exports only ioctl. Verify the SHA-256 in service.py before packaging.

    zig cc -target arm-linux-gnueabihf.2.28 -mcpu=cortex_a7 -O2 -Wall -Werror -fPIC -shared -Wl,-z,now -Wl,-z,relro -Wl,--version-script=capture.map -s capture.c -o capture.so

Run the offline tests with Python unittest discovery here. PyAV and NumPy enable synthetic H.264 decoding. Unicorn and pyelftools enable ARM emulation of the packaged adapter with simulated libc calls. Neither test uses a printer.
