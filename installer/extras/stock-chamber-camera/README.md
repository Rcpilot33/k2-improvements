# Stock Chamber Camera Optimization

Choose **Optional extras > 4. Stock Chamber Camera Optimization**. This experimental K2 Plus extra runs continuously through viewing and printing. It can start after a power cycle. There is no two-minute limit on the installed service.

The normal Fluidd camera registration and WebRTC endpoint stay in place. The extra does not change Klipper, Moonraker, nozzle cameras or the printer configuration. It works independently of the stock probe or Cartographer selection. The menu is hidden on K2 Pro.

**The hybrid reader has passed a short idle trial on one K2 Plus.** Long prints, live viewers, AI and timelapse still need testing. Frame delivery to the camera application does not prove live playback, correct AI detection, saved timelapse or a production CPU improvement. Until those are checked, supervise prints directly and do not rely on the camera for monitoring.

## Test procedure

1. Leave the printer idle. You can keep manual heating and camera viewers active. Keep SSH open. Select **View camera performance** for a five-second stock reference.
2. Select **Camera diagnostics and last error**. Look for **Adapter self-test passed** before enabling pacing. With the stock camera healthy and printer idle, this checks the current installer adapter against the printer's own system library. A private RAM file and socket stand in for the camera. Stock video stays running. The previous error for this boot may still appear above the current result.
3. Select **Install or update optimization**. The service repeats the adapter check before releasing the camera. If this check fails, it leaves stock capture running. A successful handoff briefly interrupts chamber video, AI and timelapse. Activation requires a single WebRTC listener and at least 60 frame transfers to the stock camera application. The installer enables startup only after this check. Expect **Continuous pacing**. Option 4 should say **Hybrid pacing active** once the new worker is delivering frames.
4. Select **View camera performance** again. This reads counters without changing the stream. Compare frame rate, USB requests, interrupts, host CPU, available memory and Klipper and Moonraker CPU with the same viewers and display screen.
5. Verify live motion. Power-cycle the idle printer with the Orca Device page open and let it reconnect. After startup, use option 4 to confirm **Pacing service running (boot)** and a single WebRTC process. Use option 2 to confirm advancing paced frames. Avoid option 1 during this check because it can start pacing manually. Verify live motion again and reopen the viewer if needed. Test a supervised print only after confirming video and recovery. Check the actual recording and AI behavior separately.
6. To disable and uninstall, use option 3 as described below.

## Automatic recovery

If the paced camera or WebRTC process exits after startup, the service restores stock capture and checks for advancing frames before retrying. If pacing repeatedly fails, it leaves stock video running when it can verify it. Automatic recovery can run during a print. Manual installation, update and removal require an idle printer. Heater targets do not affect these checks.

If the stock launcher left a dead PID, recovery checks the recorded USB device, camera firmware, stock binaries, driver and hotplug tracking. It can restart just the missing process or repair a stale PID file for one verified replacement. It never stops an application by a stale PID. If process ownership is ambiguous or frames do not advance, recovery stays pending. Check option 4 for the reason.

## Recover an older installation

If an enabled worker stopped with recovery pending, leave the printer idle. Choose **Update installer / apply updates** for an older package or **1. Install or update optimization** to retry with the current package. Leave the camera open in Fluidd. The installer verifies the previous listener, restores one working stock stream and starts pacing again. Existing viewers may briefly disconnect. Fluidd builds with K2 camera recovery automatically retry the same stream. Check for live motion and one WebRTC process in option 4.

During startup the service waits for a firmware WebRTC listener before launching a fallback. If both start together, the service checks printer readiness and both listeners, closes only the fallback it launched, and verifies the remaining listener twice. If ownership is unclear or the remaining process changes, activation stops and the service attempts stock recovery.

If diagnostics report a permission error reading `/proc/<pid>/exe`, pacing stopped during a process identity check. The service retries the full scan after 20 ms and again after 80 ms. If access remains denied it stops and attempts stock recovery. Check the recovery state and stock frame count before retrying. Existing installations receive this change through **Update installer / apply updates**.

To remove pacing and return to stock video, follow these steps.

1. Leave the printer idle. Viewers may briefly disconnect.
2. Under **Optional extras > 4**, select **4. Camera diagnostics and last error**. This checks service and listener state without changing anything. Look for a running process and its PID, or a stopped service with its exit code. During startup, check again after the storage and printer checks finish. Startup and recovery errors from this version are kept separately until the next start or reboot. Previous versions may have lost the original error.
3. Select **3. Recover stock video and remove pacing**. Confirm once. An absent pacing service is normal after a failed start. The installer can still restore the stock driver and remove a verified idle duplicate listener. It checks that one managed listener remains stable and stock frames advance before clearing pending recovery and removing the managed package.
4. Reopen Fluidd and check for live motion. If recovery remains pending, use option 4 to check the reason. If the printer is busy, wait for it to become idle before retrying option 3. If the camera identity or listener ownership cannot be verified, leave pacing off and save the diagnostics for review. Do not guess which process to stop or start a print while recovery is uncertain.

The installer recognizes a duplicate recorded during capture. If the recovery record confirms there were no listeners immediately before the driver was restored, the installer can also identify a duplicate that started during the restart, even before the camera application. It verifies the stock PID files, process identities, startup order and listener sockets again before acting. If only `cam_app` restarted later, the installer can still recognize the original pair. This requires an empty pre-bind scan, two listeners that started in distinct ticks within 15 seconds of the reconnect, the managed listener starting second, and one verified camera process. Older device-only records still require the extra listener to start after the camera application. A changed device, unexpected process or ambiguous timing blocks cleanup.

## How it works

The installer requires F008, the stock STD-9613V2 on USB 3-1 with firmware 20240727V003, known camera binaries and hotplug scripts, ARM hard-float support and the verified H.264 1080p15 bulk mode. A pending camera firmware change or unfamiliar setup blocks activation.

At boot, OpenWrt starts a separate process that waits up to 60 seconds for `/mnt/UDISK` to mount and the camera package to become readable. Other startup tasks continue during the wait. A timeout leaves stock capture alone and records the reason for option 4. Once storage is ready, the camera service waits up to 150 seconds for an idle printer with healthy Klipper and Moonraker services. If these conditions are unavailable, it leaves stock capture in place. Use the install option when idle to retry. Active capture does not poll the printer or stop when a print starts.

**Pacing can start with multiple viewers connected.** Switching from stock capture restarts chamber video and disconnects viewers on the old listener. The service verifies process ownership and exactly one distinct TCP listener on port 8000 for each expected WebRTC process. Additional ports, established connections and UDP streams cannot substitute for that listener. Only offline development trials require viewers to be closed.

The reader releases the stock UVC binding only for this device, negotiates the stock mode and paces bulk reads. The unchanged cam_app runs with a private V4L2 adapter. Three 1 MiB buffers in a private RAM-backed directory are mapped by cam_app. It requests frames through a local socket. No video is written to persistent storage by the adapter. The regular camera application still handles its own outputs. The adapter is loaded only for this child process. No system loader settings, kernel files or vendor scripts are changed.

### Reusable camera buffers

Pacing checks for usbfs mapping support before releasing stock video. Each capture session maps one 8 KiB USB buffer and submits one transfer at a time. The buffer leaves room beyond the camera's 5,120-byte payload for the USB short packet. The reader waits for completion before touching the data or reusing the buffer. The previous synchronous bulk read requested a fresh 16 KiB kernel buffer on every read. Linux still allocates smaller transfer bookkeeping objects.

The worker reuses one frame assembly buffer up to the largest frame seen, capped at 1 MiB. During catch-up it can hold two completed frames while assembling one more, each with the same cap. After delivery it keeps only the largest buffer for reuse. The adapter writes only the current frame length into its existing slots. If mapping fails or a USB transfer fails, the worker follows stock recovery without retrying the old synchronous reader.

After installation or **Update installer / apply updates**, option 4 should show **Reusing one mapped USB buffer and a frame buffer** while pacing is active. Check that the picture moves and option 2 shows advancing frames. To compare memory behavior, keep viewers and touchscreen state consistent and check the memory diagnostics through idle, print start, print end and cooldown. Compare the available 16 KiB and larger blocks and any allocation failures. This change does not compact memory or guarantee that other processes can allocate contiguous blocks.

### Hybrid pacing

The continuous reader checks for another USB payload immediately after each frame. It keeps reading while video data is available. Once a header-only response confirms the queue is empty, it sleeps until about 2 ms before the next expected frame, then polls every 2 ms. It estimates arrival using the earlier of one frame period after the last start and two periods after the preceding start. This limits the effect of one late read. No USB controller, interrupt or CPU scheduling settings change.

A gap of at least 1.7 frame periods (about 113 ms at 15 fps) adds to the late count. A gap alone does not restart pacing. Each new frame must still have the next camera timestamp (a step of 65000 to 68000 microseconds, allowing wraparound) and an alternating frame ID. Missing data, device errors, a stalled consumer or 450 ms without frame progress stop capture.

The reader delivers the first extra queued frame immediately. It holds the second until it confirms the queue is empty. Normally the next read is an idle header within 20 ms of the second frame's start at 15 fps. Two additional cases can now finish without restarting video.

- **Late idle header.** The next read must be a 12-byte stock idle header with the same timestamp and a toggled frame ID. It must arrive less than 6.67 ms (one tenth of a frame period) after the end of the second frame and less than half a frame period (about 33.3 ms) after its start.
- **Third queued frame.** The next frame must start within the original 20 ms with the expected timestamp and frame ID. It can start with a full 5,120-byte stock payload or fit entirely in one payload with an explicit end-of-frame flag. The reader holds both frames until the third has a consistent timestamp and frame ID, an explicit end and a matching stock idle header. The same one-tenth-period limit applies after the third frame ends. The half-period deadline still runs from the start of the second frame.

### Recovery with Fluidd open

Leave Fluidd open during automatic recovery. After 60 delivered frames the live reader can catch up in place if an idle header arrives late or a fourth queued frame arrives. It keeps the camera application, USB connection and WebRTC session running. The fourth frame uses the same payload, timestamp and frame ID checks as the third. The reader holds complete frames until it sees the matching idle header, then delivers them in order.

The whole recovery must finish within one frame period (about 66.7 ms) from the start of the second queued frame. A fifth frame, an ambiguous boundary or a missed deadline stops the attempt. The reader needs another 60 delivered frames before it can use this extension again. Options 2 and 4 report **In-place pacing recoveries**. A rising count with the same camera PID and advancing frame count shows this path worked.

Options 2 and 4 show **Pairs confirmed late** (included in confirmed pairs) and **confirmed triples** (counted separately). Each counter advances only after successful delivery and resets when the reader restarts.

Option 2 reports **Hybrid pacing, 2 ms polling**, the extra frame count, peak number queued, confirmed pairs, late frames, longest gap and slowest delivery. A late count can increase during normal recovery. Option 4 displays the active reader and any previous error. On a frame delivery failure the diagnostic includes up to eight recent frames, oldest first. Each group gives the host gap and previous delivery time in milliseconds, camera timestamp step in microseconds, empty response count and queue depth. No image data is included.

If option 4 reports **No immediate idle header** after two, three or four queued frames, check the next USB read.

- `next=payload` means more data arrived. `next=idle` means only a header arrived. Either read can be late (`late=1`).
- `EOF_ms` measures the last held frame from its start to its end. `probe_ms` measures the wait from that end to the next read. `age_ms` always starts at the second queued frame. The reader checks the limits before rounding. `late=1` means the original 20 ms window has elapsed. `at` gives the monotonic time of the read in seconds.
- `n` and `header` are the read and header lengths in bytes. `flags` gives the hexadecimal USB video flags. `toggle=1` means the frame ID changed. `step_us` gives the camera timestamp difference from the held frame, or `n/a` if the header lacks a complete timestamp.

Existing compatible installations receive this reader through **Update installer / apply updates**. An unselected extra stays uninstalled. An installed package with automatic startup disabled stays disabled. If the update cannot finish stock recovery, follow **Recover from the menu**. After removal, select option 1 to opt back in when idle.

On the verified STD-9613V2, an empty 12-byte header can toggle the frame ID after a run of full 5120-byte USB payloads with the same camera timestamp. Continuous capture holds that frame until the original frame resumes or a data packet confirms the new ID and the next timestamp. It stops on ambiguous or late confirmation. **View camera performance** counts boundaries confirmed this way. A smooth picture alone cannot confirm pacing because stock video can resume after a service failure. If the menu shows recovery pending, check option 4 before retrying.

The service reuses a single automatically restarted WebRTC listener or starts a supervised one if absent. A stream error, lost consumer or changed listener triggers stock rebind. A separate helper attempts rebind on unexpected worker exit. If in-place recovery cannot handle a timing fault after at least 60 delivered frames, the service can restart pacing automatically, including during a print with live viewers. Video may briefly disconnect. The service verifies stock frame progress, a single stable WebRTC process, printer health and camera compatibility before taking the camera back. It retains the original error in option 4. Frame counts start over when pacing resumes.

Two listeners can accept connections on TCP 8000, leaving a viewer connected to a stale video source. During automatic recovery the service keeps the managed stock listener and can disconnect viewers on a verified duplicate. It checks the original PID and start time or verifies a replacement launched by firmware during the handoff. The replacement must match the stock executable, arguments, parent, startup order and timing. Both processes must have distinct TCP 8000 sockets. Unknown processes and reused PIDs block cleanup. Recovery rechecks live process identities and sockets before disconnecting viewers.

After an ordinary pacing restart, another 900 delivered frames (about a minute at 15 fps) earn another retry. If USB reads continue but no new frame starts for 450 ms during recovery, the service allows one extra attempt after verifying stock video again. Repeated timeouts then leave stock video running. A stop request, failed stock recovery or USB device error blocks a retry. Initial activation still requires 60 delivered frames.

### Recovery during Klipper restarts

Healthy pacing continues during a restart. If a timing fault requires a full video restart during a protected `SAVE_CONFIG` or installer Klipper code update, the service restores stock video first. It waits up to five minutes for the helper to finish both restart stages and for Klipper and the motor controller to report ready three times, two seconds apart. The service also waits if the printer is temporarily unavailable during ordinary recovery. Option 4 reports the wait.

Once the checks pass, the service verifies stock frames and WebRTC ownership and attempts one reconnect for that protected restart, independently of the ordinary retry limit. Initial installation, updates and boot retain their idle checks. The camera service sends no motion or restart commands.

Existing users of this extra receive the change through **Update installer / apply updates**. To verify it on the next planned save, check option 4 for **Hybrid pacing active** and one WebRTC process, then option 2 for advancing frames. The original timing error can remain visible. If the wait times out, check printer readiness and stock video before using the menu to restart pacing.

## Updates

**Update installer / apply updates** delivers the recovery menu even if an earlier installation failed. Reopen the installer after the update. The stock-chamber-camera-stock-repair-v1 migration can repair an enabled installation with recovery pending. Choose option 3 only to remove pacing. Package refresh only applies to compatible managed installations and verifies any required stock recovery before replacing files. The boot update replaces the previous managed startup script even if the camera package is already current. It preserves whether continuous operation was enabled. A diagnostic-only installation requires explicit activation in Optional extras. A camera-only refresh does not request a printer restart. The service, when enabled, may briefly interrupt video. Incomplete verification leaves the update pending. Modified or unrelated files are preserved.

## Development

The verified K2 Plus ARM glibc 2.29 expects version 3 of the file status interface. The adapter checks both the inherited buffer file and the reopened handle. The self-test exercises initialization, format selection, buffer setup, a single simulated frame request and shutdown. It does not establish that cam_app or the WebRTC viewer can display video.

The installed package is /mnt/UDISK/bin/k2-chamber-pacing.pyz. The service uses /etc/init.d/k2-chamber-pacing and /etc/rc.d/S99k2-chamber-pacing. Runtime state is boot-local. The original bounded reader and PC decoder remain available for development independently of the menu.

Build capture.so from this directory with Zig 0.13.0. The linker map exports only ioctl. Verify the SHA-256 in service.py before packaging.

    zig cc -target arm-linux-gnueabihf.2.28 -mcpu=cortex_a7 -O2 -Wall -Werror -fPIC -shared -Wl,-z,now -Wl,-z,relro -Wl,--version-script=capture.map -s capture.c -o capture.so

Run the offline tests with Python unittest discovery here. PyAV and NumPy enable synthetic H.264 decoding. Unicorn and pyelftools enable ARM emulation of the packaged adapter with simulated libc calls. Neither test uses a printer.
