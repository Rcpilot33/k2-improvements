# K2 Improvements future work

## Validation labels and tracking

- **Validated** — No menu label. Record the result, model, tested firmware
  versions and limits of the test in the relevant documentation.
- **Experimental** — Display while the feature is still experimental.
- **Untested** — Display for the specific untested configuration or action.
- Add every new Experimental or Untested item to this list with its remaining
  test. When it passes, update the documentation, remove the applicable menu
  label and move the result to completed tests. Retain operational warnings.

### Experimental

| Feature | Remaining check |
|---|---|
| [K2 Plus kernel and firmware](installer/kernel_slots.py) | [Kernel comparisons](#idle-and-kernel-comparisons) cover installation, dual-slot updates, switching, one-time boot and return to stock. |
| [OTA preparation and direct update from custom](INSTALL.md#creality-firmware-changes) | [Retest OTA recovery](#next-test--rc2-firmware-downgrade-and-ota-recovery) for each package and direction. |
| [Return to stock PR Touch and restore saved probe profiles](INSTALL.md#return-to-stock-pr-touch) | [Probe recovery](#probe-and-mesh-regressions) after an interrupted conversion, including retry and rollback. Both normal directions passed on RC2. |
| [PR Touch adaptive mesh](installer/extras/prtouch-adaptive-mesh/README.md) | [Mesh regressions](#probe-and-mesh-regressions) on Plus and Pro, plus the isolated K2 Standard trial on RC4. |
| [Page cache maintenance](installer/menus/workflows.sh) | [Memory tests](#idle-and-kernel-comparisons) for one-time clearing, restart behavior and upgrades from the earlier experimental package. |
| [Obico](features/obico/README.md) | Unsupported and outside the guided menu. Before offering it, fix repeat installation and verify clean setup, a failed-install retry, connection and monitoring. |

### Untested

| Feature | Remaining check |
|---|---|
| [Firmware outside documented coverage](installer/detect/printer_fw.sh) | Track each new model and version in [firmware testing](#next-test--rc2-firmware-downgrade-and-ota-recovery). Verify the advisory in both setup paths and OTA review. Keep unknown versions and offline-only reviews distinct. |
| [JimmyV original legacy mount](installer/extras/cartographer-offset-setup/README.md) | With the original Y=36 mm hardware, verify clearance, homing and mesh limits. Both final variants have passed. |
| [Cartographer V4.2 firmware 6.3.0 Lite](features/cartographer/firmware/README.md) | Verify installer flashing, reconnect and calibration if testing Lite. RC3 confirmed the Full image. |
| [Printer firmware USB-stick preparation](installer/menus/printer_fw.sh) | Outside the guided menu. Verify detection, image choice, copy, filename and readback on a real stick, then supervised end-to-end recovery before enabling it. |

## Next test — RC2 firmware downgrade and OTA recovery

- [ ] **Retest the revised OTA workflow on K2 Plus.** The original
  `1.1.8.2 → 1.1.8.0` downgrade succeeded. Repeat with the updated installer
  under supervision. Record the starting and ending firmware, kernel,
  running slot and next boot slot. Follow the
  [firmware change guide](INSTALL.md#creality-firmware-changes).
  - [ ] Check backups, OTA review, proposed repairs and kernel sync.
    Verify the correct firmware baseline after reboot, preserved overrides,
    probe profile, mesh mode, saved meshes, Z offsets and selected extras.
    Check the first supervised home, mesh and print.
  - [ ] Check that an incomplete review keeps the previous baseline, a
    retry completes safely and a second update offers no duplicate repairs.
  - [ ] Track direct updates from a custom kernel separately from stock.
    Record each package and direction tested, including the return upgrade.
    Confirm recovery options before any operation that could replace the
    stock fallback.
- [ ] **RC2 earlier firmware coverage.** Check each image offline first.
  Record installer, OTA recovery, probe, print and kernel results separately.
  The current kernel checks recognize Plus `1.1.8.0` and `1.1.8.2` only.
  Keep older kernel trials pending until the specific build is supported.
  - [ ] Identify the installed version of the image labeled `1.1.8.01`.
    Confirm general installer coverage on `1.1.8.2` beyond the kernel tests.
  - [ ] Review `1.1.7.0`, `1.1.6.8` (image needed), `1.1.6.5`, `1.1.6.4`
    and `1.1.6.1`.
  - [ ] Review `1.1.5.5`, `1.1.5.2`, `1.1.4.11`, `1.1.4.8` and `1.1.3.13`.
- [ ] **K2 Standard and Pro.** Verify OTA recovery on hardware for each
  model on `1.1.8.9` and `1.1.8.16` after the offline review. Check the
  board and structure requirements. Confirm Standard `1.1.5.5` separately.

## Completed printer tests

- [x] K2 Standard F021 on `1.1.8.3`.
- [x] RC2 K2 Plus `1.1.8.0` switched between Cartographer and PR Touch
  in both directions. Verified saved profile restoration, plate-specific
  meshes, the four mesh controls and first-layer quality after switching.
- [x] RC3 K2 Pro `1.1.8.3` Stranula homing and Orca template printing.
- [x] JimmyV final mounts with and without 3DO. Optional mesh-only front
  travel confirmed on K2 Plus.
- [x] RC3 Cartographer V4.2 flashed through the installer from `6.2` to
  `6.3.0 Full`. Dedicated Cartographer disconnect test stopped as expected.
- [x] PR Touch global Z-offset recovery after power loss.
- [x] KAMP purge and all four Creality Print template variants on Plus
  `1.1.5.5`. Stock PR Touch created, saved and reused separate meshes.
- [x] Creality Print, OrcaSlicer and Both picker options, Fluidd selectors
  and plate mappings for all plates on hand, including PR Touch saved
  meshes and Cartographer model selection. Global Z-offset dialogs passed.
  Only add new plate checks if a new plate or mapping becomes available.
- [x] Automatic reporting photo blocking on K2 Plus `1.1.8.0` in `development`.

## Release candidate and fleet checks

For new work, add any untested paths here with the model, firmware and
expected result. Record the candidate commit and outcome for each printer.
Keep raw logs, images and backups outside the repository.

- [ ] Test the same `integration-testing` candidate on all four printers
  before releasing to `main`. Bring fixes back into `development` and
  retest affected paths if the candidate changes.
  - [ ] RC1 — K2 Plus, Cartographer with JimmyV final 3DO. Confirm the
    development update and memory management before final integration.
  - [ ] RC2 — K2 Plus, stock PR Touch. Compare saved and adaptive first
    layers after the development and integration updates.
  - [ ] RC3 — K2 Pro, Cartographer with Stranula. Check the upgrade and
    print path without Plus-only kernel or memory changes.
  - [ ] RC4 — K2 Standard. Confirm the clean installation, fixed purge,
    KAMP when selected, and single-material and filament-change paths.
- [ ] Cover fresh setup and **Update installer / apply updates**. Verify
  preserved settings, repeat updates, completed migrations, failed-action
  retries and that incompatible or unselected extras stay untouched.
  Check that tested menu entries have no validation label and remaining
  warnings match the actual hardware and firmware.

## Idle and kernel comparisons

- [ ] Collect idle logs, uptime and memory counters from RC1, RC2 and RC3
  before the next comparison update or restart.
- [ ] Before switching branches, run the read-only kernel inventory on an
  idle K2 Plus with heaters off. Record board and firmware details, compare
  the other Plus and inventory RC3 separately. Keep the results private.
  See the initial inventory checklist in the separate kernel qualification plan.
- [x] K2 Plus kernel ran on `1.1.8.0` and `1.1.8.2`.
- [ ] **K2 Plus — compare stock and custom kernels.** Keep a stock
  baseline for comparison. Follow the recovery checklist in the kernel
  qualification plan before boot testing.

  - [ ] Verify live boot and root filesystem slots, driver compatibility
    and backups. Demonstrate stock recovery without Linux, networking or
    the touchscreen before attempting a diagnostic boot.
  - [ ] Confirm coverage of the supervised one-time boot, return to the
    stock default, persistent A/B switching, dual-slot installation and
    stock restoration. Verify hardware and services before motion.
  - [ ] Test memory compaction separately from native Cartographer USB ACM.
    Compare allocation stalls, OOM events and Klipper timing at idle and
    after repeated installer updates, including the delayed failure window.
    Check USB reconnects, the existing bridge and stock PR Touch operation.
  - [ ] Compare manual clean-cache clearing and opt-in restart clearing.
    Check before/after counters, printer-busy safeguards, the default-off
    setting and retention of existing preferences. On Plus `1.1.8.0`,
    upgrade the earlier experimental package and check the restart hook.
    Verify one clear per eligible restart and none after a failed restart.

## After kernel testing

- [ ] **RC2 — investigate the intermittent CM-2798E extruder motor fault.**
  Compare motor discovery and retry timing on the failed B → B restart
  and the successful A → B boot. Look for a way to prevent the fault.
  Keep existing K2 Improvements restart protections unchanged.

  - [ ] Leave healthy kernel switches alone. If the fault recurs, test
    one protected `FIRMWARE_RESTART` only for confirmed `key798` on motor
    `e` while the printer is idle, heaters are off and Klippy is reachable.
    Recovery from this fault after a kernel switch remains unverified.
  - [ ] Wait for Klipper, `motor_ready`, the probe and both CFS units.
    Distinguish transient `key298` during reconnect from CM-2798E. If
    recovery fails, keep the fault visible and stop without retrying.
    Verify homing separately under supervision.

## Separate camera experiment

- [ ] **K2 Plus — test native camera capture without the pacing service.**
  Keep this camera-only kernel experiment
  outside the original eight builds. Offline comparison passed. After
  recovery and baseline qualification, review the driver changes before
  requesting a supervised trial. Compare interrupts, host CPU, frame
  delivery and Klipper timing. Keep Creality's camera applications.

## Remaining hardware and compatibility checks

- [ ] **K2 Pro** — Verify optional JimmyV mesh-only front travel with
  compatible hardware and confirmed clearance. Check normal travel limits
  after scanning. This extension is unavailable on Standard.
- [ ] **K2 Standard** — Verify [mount-specific limits](K2-STANDARD.md)
  on available hardware, including Stranula spacer clearance, endstops,
  brush, chute, cabling, fixed purge and cold-start homing.
- [ ] **K2 Pro Creality Print templates** — Check a native 7.1 export and
  physical prints with the four variants. Compare 7.3 flush enabled and
  disabled. The Pro Orca printing test is complete.
- [ ] **Nozzle USB and camera AI protection** — Confirm cold boot and probe
  enumeration without manual power, factory off requests without a USB
  disconnect, blocked nozzle AI preferences and unaffected enclosure AI.
- [ ] **Fluidd fan and CFS controls** — Compare fan commands with the
  touchscreen. Check slots, external spool, RFID and manual assignments,
  reconnects, idle feed/retract and lockouts while busy or disconnected.
- [ ] **WebRTC camera** — Recheck Firefox and Chromium playback on current
  firmware and record browser versions before updating the FAQ.

## Feature backlog

- [ ] **K2 Plus — investigate CPU use by Creality's `/usr/bin/Monitor` watchdog.**
  On RC1, the watchdog checked ten services about every ten seconds using
  separate `ps`, `grep` and `wc` pipelines. Its child processes averaged
  roughly 3% of total CPU during an idle test.

  Measure the cost across multiple polling cycles and investigate whether
  the checks can run more efficiently while preserving automatic service
  recovery. Compare `Monitor.log` restart times with camera recovery logs
  to check whether concurrent restarts contribute to duplicate
  `webrtc_local` listeners.

## Probe and mesh regressions

- [ ] **K2 Plus probe recovery** — Exercise remaining interruption, retry
  and rollback cases for both saved profiles on supported stock and
  dual-slot setups. Check the following on the recovered setup.

  - [ ] Confirm the printer is idle and the stock probe hardware is in
    place. Back up the current setup and preserve unrelated custom settings.
  - [ ] Confirm only the intended probe configuration and services load
    after a full power cycle. Verify the profile before supervised homing.
    Check FilamentDeck, Moonraker settings, mount and custom mesh limits.
  - [ ] Verify PR Touch offsets and a fresh full-bed mesh. Check that
    Cartographer calibration and saved PR Touch profiles stay separate.

- [ ] **RC4 camera after cold boot** — On F021 1.1.8.3 check first frames
  in Fluidd and Creality Print. One startup lost `cam_app` after a frame
  timeout with two `webrtc_local` processes. Starting capture again and
  refreshing in Creality Print restored both viewers. Confirm after reboot.
- [ ] **Experimental Standard Bed Assist** — Test on RC4, F021 1.1.8.3,
  stock PR Touch, in `k2-standard-adaptive-mesh`. Check the disabled default,
  both soak timers, STC Bed Drop, settings after restart and no chamber heater.
  Test fan cycling without boost first. Then check temperature and travel
  limits, both boost modes, cancellation, timeout and bed restoration before
  probing. Confirm saved and adaptive first layers. Check Mesh Heat Soak in
  the Plus and Pro editors and confirm their active heating is unchanged.

- [ ] **RC4 K2 Standard adaptive mesh** — Test `k2-standard-adaptive-mesh`
  from `integration-testing` on stock PR Touch, F021 firmware `1.1.8.3`,
  board `CR0CN200400C10`, structure `0`. The three stock module hashes
  matched on RC4. Keep the trial separate from kernel and memory changes.
  - [ ] Before calibration, verify the Standard screw update on RC4. Check
    front left (12, 50), front right (247, 50), rear right (247, 215) and
    rear left (12, 215) with PR Touch. Check the bed drop against
    `custom/overrides.cfg` and confirm a repeat update leaves it unchanged.
  - [ ] Replace the saved 11×11 default with a supervised full calibration
    matching RC4's configured 19×19 grid. Verify it survives restart.
  - [ ] Check opt-in installation and updates. Test Adaptive, Saved, Toggle
    and Status in Fluidd, including mode persistence through restart.
  - [ ] Run the mesh checks below on the single-Z, fan-only Standard.
    Confirm no tilt or chamber heating. Record results before promotion.

- [ ] **Stock PR Touch adaptive mesh on Plus and Pro** — Check small,
  large and rectangular prints against the full grid. Verify spacing,
  first-layer coverage including brims and supports, the KAMP purge
  margin and temporary full-bed fallback when bounds are unavailable.

  - [ ] Use one configurable machine soak, then Z tilt where supported,
    nozzle cleaning and final Z homing. Probe before purging. Avoid a
    second soak or tilt cycle. Leave Cartographer behavior unchanged.
  - [ ] Confirm compensation stays active while printing. Verify no
    temporary profile reaches `SAVE_CONFIG` or replaces `default`,
    temperature or plate profiles after completion, cancellation, failed
    probing or restart.
  - [ ] Test switching back to saved meshes after a small adaptive print.
    Start a full-bed job at the same temperatures and on the same plate.
    Verify it loads the original full mesh or creates one if missing.
    Compare saved profiles before and after, including after a restart.

## Slicer feature backlog

- [ ] **Stock OrcaSlicer 2.5.4 — prompt for machine heat soak when sending G-code.**
  Prototype a desktop post-processing helper. Offer printer default, zero,
  1–120 minutes or cancel. Apply `SOAK_TIME` only to the upload copy's
  `START_PRINT` command. Preserve CFS mapping, slicer settings and the
  separate mesh soak. Verify that cancel stops the upload and local exports
  skip the prompt. Check whether the helper can distinguish **Upload** from
  **Upload and Print**.
