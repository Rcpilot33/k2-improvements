#!/bin/sh
# Stable update migrations.  Never rename or reuse an id after release.
# id|component|detector|reason

migration_catalog() {
    cat <<'EOF'
installer-menu-command-v1|menu-command|is_menu_command|Install the k2 SSH command to open the installer from any directory
prtouch-adaptive-mesh-v1|prtouch-adaptive-mesh|is_prtouch_adaptive_mesh|Refresh opted-in temporary PR Touch meshing and the shared first-layer scanner
prtouch-adaptive-mesh-v2|prtouch-adaptive-mesh|is_prtouch_adaptive_mesh|Match the PR Touch spiral to the temporary mesh and keep the result in memory
prtouch-adaptive-mesh-v3|prtouch-adaptive-mesh|is_prtouch_adaptive_mesh|Prevent PR Touch cleanup from queuing the temporary mesh as the saved default
prtouch-adaptive-mesh-v4|prtouch-adaptive-mesh|is_prtouch_adaptive_mesh|Group Adaptive, Saved, Toggle and Status buttons in Fluidd for PR Touch
cartographer-last-known-status-v1|cartographer|is_cartographer|Reload the probe reader to retain hardware and firmware identification during prints
cartographer-firmware-variant-v1|cartographer|is_cartographer|Reload the Cartographer reader to identify 6.3.0 Full and Lite builds
cartographer-chip-id-v1|cartographer|is_cartographer|Install the Cartographer accelerometer ID reader and enable it for firmware selection
cartographer-scan-abort-planner-limits-v1|cartographer|is_cartographer|Restore active K2 motion planner limits after an interrupted Cartographer scan
bed-assist-stc-drop-v1|macros|is_macros|Add the printer-limited STC Bed Drop setting to the Bed Assist editor
cartographer-touchscreen-get-mesh-v1|cartographer|is_cartographer|Restore the Creality touchscreen mesh read used during self-check to prevent a missing get_mesh callback (2184)
moonraker-maintained-fork-v1|moonraker-source|is_managed_moonraker|Switch existing managed Moonraker to Rcpilot33/moonraker k2, preserving printer configuration and virtualenv; restart Moonraker only
moonraker-dashboard-subscriptions-v1|moonraker-source|is_managed_moonraker|Reuse Klipper configuration across dashboard connections, recover missing snapshots and release unused subscriptions when viewers disconnect. Restarts Moonraker only.
moonraker-metadata-queue-v1|moonraker-source|is_managed_moonraker|Prevent Moonraker from freezing when a queued G-code file already has current metadata. Restarts Moonraker only.
virtual-sdcard-ignored-tool-position-v2|virtual-sdcard-guard|is_virtual_sdcard_guard|Count ignored tool-selection lines in the saved file offset so refill and pause resumes start at complete G-code lines
resume-off-fan-defaults-v1|macros|is_macros|Restore zero-speed model and side fans without generating an empty M106 speed after refill or pause
cartographer-stationary-probe-motion-wait-v1|cartographer|is_cartographer|Complete positioning before stationary Scan probe sampling so Z tilt and screws tilt can start from a lowered bed while retaining the sensor sample timeout; reload through the protected restart
prtouch-final-z-after-tilt-v1|macros|is_macros|Re-home native PR Touch Z at 140 C after tilt and nozzle cleaning for both saved and new meshes; recheck plate Z offsets after updating
start-print-fast-stop-stock-mesh-v1|start-print-fast-stop|is_start_print_fast_stop|Stop native PR Touch mesh calibration at a completed sample boundary and restore probe state and temporary motion limits without saving a partial mesh
start-print-fast-stop-stock-soaks-v1|start-print-fast-stop|is_start_print_fast_stop|Stop no-Carto machine and mesh heat soaks promptly and unwind nested mesh macros after canceled M191 waits
plate-aware-mesh-slicer-choice-v1|plate-aware-mesh|is_plate_aware_mesh|Add the Cartographer-style Creality Print, Orca, or Both picker and retain the saved preference during updates; existing stock setups without a choice keep Both
global-prtouch-offsets-slicer-choice-v4|global-prtouch-offsets|is_global_prtouch_offsets|Show the selected slicer's standard plates in the no-Carto global editor while preserving all saved offsets and custom plate names
global-prtouch-offsets-initial-default-v3|global-prtouch-offsets|is_global_prtouch_offsets|Initialize new no-Carto offset tables at -0.080 mm while preserving existing saved global values and the native PR Touch baseline
global-prtouch-offsets-compact-ui-v2|global-prtouch-offsets|is_global_prtouch_offsets|Replace the stacked no-Carto prompt with a compact Cartographer-style dialog while preserving every saved offset and existing editor
global-prtouch-offsets-editor-v1|global-prtouch-offsets|is_global_prtouch_offsets|Refresh the opted-in no-Carto global Z editor and its baseline-relative plate-selection handoff
cartographer-jimmyv-mesh-front-travel-v1|cartographer|is_cartographer|Install a mesh-scoped Y=-6 guard; enable only through JimmyV mount setup after confirming spacer removal and physical clearance
start-print-managed-backups-v1|cartographer-plate-workflow|is_carto_plate_workflow|Stop retaining redundant backups of installer-managed START_PRINT wrappers
material-z-managed-backups-v1|material-z-offsets|is_material_z_offsets|Stop retaining redundant backups of installer-managed START_PRINT files
save-config-cxsave-retention-v1|save-config-restart|is_save_config_restart|Clear completed automatic saves, skip unchanged writes, and retain only five printer config backups
better-init-provider-polling-v1|better-init|is_better_init|Refresh Improved Init service discovery to prevent empty Moonraker polling loops and reduce recurring status overhead
start-print-fast-stop-m191-handoff-v1|start-print-fast-stop|is_start_print_fast_stop|Hand canceled M191 waits directly to END_PRINT without a redundant bed restoration move
start-print-fast-stop-waits-v1|start-print-fast-stop|is_start_print_fast_stop|Allow Creality Fast Stop to end an active M191 chamber wait
start-print-fast-stop-1155-v1|start-print-fast-stop|is_start_print_fast_stop|Enable cancel-aware START_PRINT execution on Creality firmware 1.1.5.5 and newer
kamp-first-layer-footprint-carto-v1|cartographer|is_cartographer|Replace whole-file prime-tower scanning with complete first-layer extrusion bounds for adaptive meshes
kamp-first-layer-footprint-kamp-v1|kamp-adaptive-purge|is_kamp|Replace whole-file prime-tower scanning with complete first-layer extrusion bounds for KAMP mesh and purge placement
kamp-cfs-wipe-exit-v1|kamp-adaptive-purge|is_kamp|Move straight inside the Y travel limit after a CFS wipe before crossing to the KAMP purge start
kamp-front-center-fallback-v1|kamp-adaptive-purge|is_kamp|Use the CP front-center purge when no adaptive corridor fits, or skip if configured travel does not allow it
kamp-mesh-bounds-report-carto-v1|cartographer|is_cartographer|Reload scanner support for console mesh-boundary reports
kamp-mesh-bounds-report-kamp-v1|kamp-adaptive-purge|is_kamp|Reload scanner support for console mesh-boundary reports
kamp-mesh-bounds-report-macros-v1|macros|is_macros|Report combined geometry and requested mesh bounds with scan duration before Cartographer meshing
prime-tower-scan-timer-carto-v1|cartographer|is_cartographer|Reload prime-tower scanner to report completed scan duration in the console
prime-tower-scan-timer-kamp-v1|kamp-adaptive-purge|is_kamp|Reload prime-tower scanner to report completed scan duration in the console
cartographer-slicer-colors-v1|cartographer-plate-workflow|is_carto_plate_workflow|Refresh Fluidd plate colors: green for Creality Print and Default, purple for Orca
cartographer-dual-slicer-plates-v1|cartographer-plate-workflow|is_carto_plate_workflow|Add persistent Creality Print, OrcaSlicer, or Both plate selectors while preserving existing calibration models
macro-user-comment-spacing-v1|macros|is_macros|Keep START_PRINT setting comments separated from their values so configuration editors expose every setting
cartographer-final-z-mode-macros-v1|macros|is_macros|Add a persistent Touch or Scan final Z choice to START_PRINT while keeping Touch as the default
cartographer-final-z-mode-plate-v1|cartographer-plate-workflow|is_carto_plate_workflow|Load a Touch plate model only when Touch is selected for final Z
cartographer-scan-only-load-v1|cartographer-plate-workflow|is_carto_plate_workflow|Let the Cartographer load button work without a Touch model in Scan final Z mode
audit-cartographer-config-runtime-safety-v1|cartographer|is_cartographer|Back up managed Cartographer settings and restore configured motion limits automatically after an aborted mesh
memory-diagnostics-disconnect-v1|memory-diagnostics|is_memory_diagnostics|Release the diagnostic worker when Klipper disconnects or restarts
audit-memory-diagnostics-worker-v1|memory-diagnostics|is_memory_diagnostics|Move procfs sampling and UDISK logging off Klipper's motion reactor
memory-diagnostics-transient-recovery-v1|memory-diagnostics|is_memory_diagnostics|Track short-lived Klippy and camera workers, contiguous memory lows and five-minute recovery
audit-abort-homing-patcher-safety-v1|abort_homing|is_abort_homing|Back up webhooks.py, reject partial patches, and replace it atomically
audit-cartographer-install-safety-v1|cartographer|is_cartographer|Preserve SAVE_CONFIG data, verify probe XY offsets, and tolerate a missing Cartographer object during patched homing
audit-macro-motion-heater-safety-v1|macros|is_macros|Home XY before an unhomed Cartographer Z axis, limit M191 S0 to the chamber, and use robust Cartographer detection
cartographer-z-rehome-preposition-guard-v1|cartographer|is_cartographer|Refresh K2 homing so a disconnected Cartographer blocks the fast Z10 pre-positioning move on repeated Z homing
cartographer-scan-model-homing-guard-v1|cartographer|is_cartographer|Refresh K2 homing so a missing Cartographer scan model stops scanner-controlled Z homing before motion
cartographer-mesh-defaults-override-v1|cartographer|is_cartographer|Set durable Cartographer defaults to a 150 mm/s, one-run spiral mesh for reliable Full and Lite sampling
cartographer-mesh-grid-defaults-v2|cartographer|is_cartographer|Set untouched Cartographer meshes to a 50 by 50 grid at 150 mm/s while preserving explicit user choices
cartographer-optional-kamp-order-v2|cartographer|is_cartographer|Keep optional KAMP settings after core M191 settings without creating KAMP settings on printers where the extra is absent
cartographer-fluidd-namespace-bootstrap-v1|cartographer|is_cartographer|Create the Fluidd database namespace when a wiped printer has not initialized it before Cartographer macro layout setup
cartographer-current-mcu-api-v1|cartographer|is_cartographer|Refresh SAFE_MOVE_Z and Z-homing connection checks for the current Cartographer MCU interface, then reload through the protected restart
cartographer-safe-move-trigger-cleanup-v1|cartographer|is_cartographer|Refresh Cartographer so an unexpected SAFE_MOVE_Z trigger finalizes the K2 motor stop before disarming probe homing, then reload through the protected restart
cartographer-active-disconnect-cleanup-v1|cartographer|is_cartographer|Refresh Cartographer active-probe disconnect cleanup and mesh abort checkpoints, then reload through the protected restart
cartographer-integration-review-v1|cartographer|is_cartographer|Refresh Cartographer integration warning cleanup and branch discovery, then reload through the protected restart
cartographer-plugin-runtime-artifacts-v2|cartographer|is_cartographer|Migrate the Cartographer plugin checkout while preserving harmless untracked runtime bytecode and operator files
cartographer-plugin-main-promotion-v1|cartographer|is_cartographer|Migrate the Cartographer plugin checkout from the integration branch to released main, then reload through the protected restart
cartographer-fluidd-post-restart-layout-v2|cartographer|is_cartographer|Reapply and verify persistent Cartographer Fluidd grouping after the upgraded macros are active
main-451901d-cartographer-temperatures|cartographer|is_cartographer|Cartographer touch-home temperature diagnostics changed
main-eb60d34-cartographer-touch-defaults|cartographer|is_cartographer|Cartographer touch calibration defaults changed
main-7fb13f9-touchscreen-offset|cartographer|is_cartographer|Cartographer touchscreen Z-offset compatibility was added
main-2377a50-live-touchscreen-offset|cartographer|is_cartographer|Live touchscreen Z-offset mirroring changed
main-a4256d7-touchscreen-sign|cartographer|is_cartographer|Touchscreen Z-offset sign handling changed
main-db05901-safe-z-ack|cartographer|is_cartographer|Cartographer SAFE_MOVE_Z acknowledgement changed
main-76b3de6-safe-z-guard|cartographer|is_cartographer|Guarded Cartographer SAFE_MOVE_Z handling changed
main-31fe963-safe-z-queue|cartographer|is_cartographer|Cartographer SAFE_MOVE_Z queuing changed
main-ccd093f-safe-z-complete|cartographer|is_cartographer|Cartographer SAFE_MOVE_Z completion reporting changed
main-cb798e3-safe-z-carto-endstop|cartographer|is_cartographer|Cartographer SAFE_MOVE_Z scan-endstop protection is ready for testing
main-safe-z-carto-retreat-v1|cartographer|is_cartographer|Artificial-Z Cartographer stops now retreat the bed before preparation continues
main-safe-z-backup-retreat-v1|cartographer|is_cartographer|Artificial-Z backup stops now retreat and report completion without waiting for a timeout
main-safe-z-completion-ack-v1|cartographer|is_cartographer|Artificial-Z recovery now acknowledges the requested move without a second nozzle approach
main-safe-z-clearance-target-v1|cartographer|is_cartographer|Artificial-Z recovery now stops directly at guarded Z30 when Cartographer does not trigger
cartographer-reconnect-temperature-v1|cartographer|is_cartographer|Initialize MCU temperature sampling before configuring a probe connected after startup
main-99f5328-save-config|save-config-restart|is_save_config_restart|SAVE_CONFIG firmware-restart behavior changed
main-611cde3-save-config-guard|save-config-restart|is_save_config_restart|SAVE_CONFIG protection was expanded to every install path
main-4b6aa14-abort-restart|abort_homing|is_abort_homing|Abort Homing installation restart handling changed
main-02272a5-screws-restart|screws_tilt_adjust|is_screws_tilt|Screws Tilt installation restart handling changed
main-87f0841-m191-bed-assist|macros|is_macros|M191 chamber bed assistance became reversible
main-a9c305d-m191-response|macros|is_macros|M191 response syntax was corrected
main-825ce65-chamber-target|macros|is_macros|START_PRINT and M191 now respect the requested chamber temperature
main-2b7bbd3-macro-defaults|macros|is_macros|Material and Cartographer override defaults changed
main-07a189d-carto-plate-macros|cartographer-plate-workflow|is_carto_plate_workflow|Grouped Cartographer plate-profile macros were added
main-a633065-carto-model-syntax|cartographer-plate-workflow|is_carto_plate_workflow|Cartographer model selection syntax was corrected
main-513a452-carto-plate-workflow|cartographer-plate-workflow|is_carto_plate_workflow|Cartographer plate selection workflow changed
main-b9db389-kamp-retraction|kamp-adaptive-purge|is_kamp|KAMP purge retraction handoff changed
main-7ec1fa6-kamp-install|kamp-adaptive-purge|is_kamp|KAMP installation and include wiring changed
main-d58c860-plate-mesh|plate-aware-mesh|is_plate_aware_mesh|Optional plate-aware saved meshes were added
main-c293d81-plate-soak|plate-aware-mesh|is_plate_aware_mesh|Missing saved-mesh soak became configurable
main-b80d3f7-r3men-install|r3men-bed|is_r3men_bed|R3MEN installation formatting was corrected
main-d6c9674-r3men-power|r3men-bed|is_r3men_bed|R3MEN heater-bed power configuration was corrected
updater-40c2982-kamp-preservation-scope-v1|kamp-adaptive-purge|is_kamp|KAMP legacy migration now keeps only user-facing settings and removes defaults imported by the updater
main-b0c7efe-cartographer-v2|cartographer|is_cartographer|Cartographer Python reload, adaptive mesh, prime-tower, and Safe Z fixes are available
main-b0c7efe-macros-v2|macros|is_macros|Validated START_PRINT, M191, mesh, and prime-tower workflow fixes are available
main-b0c7efe-save-config-v2|save-config-restart|is_save_config_restart|SAVE_CONFIG now uses the protected Klippy-code restart path
main-b0c7efe-abort-homing-v2|abort_homing|is_abort_homing|Abort Homing now reloads patched Python safely
main-b0c7efe-screws-tilt-v2|screws_tilt_adjust|is_screws_tilt|Screws Tilt installation now reloads patched Python safely
main-b0c7efe-kamp-v2|kamp-adaptive-purge|is_kamp|KAMP settings, purge safety, prime-tower scanning, and activation changed
main-b0c7efe-carto-plate-v2|cartographer-plate-workflow|is_carto_plate_workflow|Cartographer plate workflow generation and guidance changed
main-b0c7efe-plate-aware-v2|plate-aware-mesh|is_plate_aware_mesh|Plate-aware mesh installation and soak behavior changed
updater-kamp-interactive-refresh-v1|kamp-adaptive-purge|is_kamp|KAMP updates now offer settings and firmware-retraction questions before the shared protected restart
main-m191-chamber-circulation-v1|macros|is_macros|M191 now lowers the bed, circulates chamber air, and waits for the original bed temperature after assisted heating
main-m191-cleanup-response-v1|macros|is_macros|M191 assisted-heating cleanup messages were corrected for the K2 command parser
macros-fluidd-namespace-bootstrap-v1|macros|is_macros|Create the Fluidd database namespace when a wiped printer has not initialized it before Bed Assist layout setup
macros-fluidd-post-restart-layout-v2|macros|is_macros|Reapply and verify persistent Bed Assist Fluidd grouping after the upgraded macros are active
installer-protected-motor-ready-v1|save-config-restart|is_save_config_restart|Installer code reload now requires K2 motor readiness before one firmware reset
save-config-stock-then-firmware-v1|save-config-restart|is_save_config_restart|SAVE_CONFIG now completes its stock restart before one guarded firmware reset
save-config-stock-restart-v1|save-config-restart|is_save_config_restart|SAVE_CONFIG restored to its stock host restart with no wrapper or firmware reset
save-config-fault-recovery-v1|save-config-restart|is_save_config_restart|SAVE_CONFIG firmware restart now also recovers failed K2 motor initialization
installer-startup-fault-recovery-v1|save-config-restart|is_save_config_restart|Installer final restart now recovers failed K2 motor initialization with one firmware reset
test-stock-case-fan-release-v1|macros|is_macros|Stock-probe pre-print now releases Creality's one-time 100% case-fan override
test-low-chamber-no-wait-v1|macros|is_macros|Chamber targets at or below 35 C no longer block pre-print or missing-mesh creation
test-low-chamber-target-policy-v2|macros|is_macros|All mesh paths now use a 2 C chamber-fan margin and keep the heater off at or below 35 C
case-fan-firmware-scope-v1|macros|is_macros|The stock pre-print case-fan release is now enabled only on confirmed affected firmware
m191-bed-assist-tolerance-v1|macros|is_macros|M191 now skips bed assistance when the chamber is within 3 C of its active-heating target
cartographer-prtouch-command-compat-v1|cartographer|is_cartographer|Cartographer now retains safe call compatibility for stock PR-Touch homing commands
cartographer-prtouch-version-report-v2|cartographer|is_cartographer|Cartographer now advertises the hardware-free PR Touch status object required for Creality's complete pre-file preparation selection
cartographer-ota-preparation-v1|cartographer-preparation|is_cartographer_preparation|Restore missing Cartographer compatibility for Creality nozzle cleaning and calibration before printing after a firmware update
case-fan-cartographer-release-v1|macros|is_macros|The firmware-gated pre-print case-fan release now applies to Cartographer
firmware-11313-fan-switch-compat-v1|macros|is_macros|Firmware 1.1.3.13 no longer reports its missing temperature-fan switch command
virtual-sdcard-upload-boundary-v1|virtual-sdcard-guard|is_virtual_sdcard_guard|Virtual SD printing now ignores a verified multipart closing boundary only at physical EOF
case-fan-demand-aware-release-v1|macros|is_macros|The case-fan release now requires the direct 100 percent override and preserves active chamber cooling
managed-overrides-cleanup-v1|macros|is_macros|Obsolete probe, case-fan, and duplicate Cartographer Touch override entries are removed
case-fan-1152-release-v1|macros|is_macros|Firmware 1.1.5.2 now releases a direct 100 percent case-fan override at print preparation when chamber cooling is idle
cartographer-fluidd-layout-v1|cartographer-plate-workflow|is_carto_plate_workflow|Cartographer plate macros now receive default Fluidd aliases and category organization
cartographer-fluidd-colors-v1|cartographer-plate-workflow|is_carto_plate_workflow|Cartographer plate macro actions now receive default Fluidd colors
cartographer-fluidd-rgb-colors-v2|cartographer-plate-workflow|is_carto_plate_workflow|Cartographer plate macro colors now use Fluidd-compatible RGB values
cartographer-fluidd-orange-calibration-v3|cartographer-plate-workflow|is_carto_plate_workflow|Cartographer calibration macro accents now use orange for clearer visual separation
cartographer-plate-fluidd-post-restart-layout-v2|cartographer-plate-workflow|is_carto_plate_workflow|Reapply and verify named Cartographer selector visibility after the upgraded macros are active
cartographer-global-z-optional-v2|cartographer-plate-workflow|is_carto_plate_workflow|The global Touch-offset editor is now a separate optional feature
global-touch-offsets-live-editor-v1|global-touch-offsets|is_global_touch_offsets|The optional global Touch-offset editor uses a live Fluidd control and saves without SAVE_CONFIG
global-touch-offsets-camera-resolver-v2|global-touch-offsets|is_global_touch_offsets|Global Carto Touch Z Offsets restores Creality camera support
global-touch-offsets-category-v3|global-touch-offsets|is_global_touch_offsets|Global Carto Touch Z Offsets moves its macro into the Z Offsets category
global-touch-offsets-shared-ui-v4|global-touch-offsets|is_global_touch_offsets|Global Carto Touch Z Offsets now shares one safe Fluidd overlay with the material editor
global-touch-offsets-fluidd-namespace-bootstrap-v1|global-touch-offsets|is_global_touch_offsets|Create the Fluidd database namespace when a wiped printer has not initialized it before Global Touch Offset layout setup
global-touch-offsets-fluidd-post-restart-layout-v2|global-touch-offsets|is_global_touch_offsets|Reapply and verify persistent Global Carto Touch Fluidd grouping after the upgraded macros are active
global-touch-offsets-live-save-v5|global-touch-offsets|is_global_touch_offsets|Saving Global Carto Touch Z offsets now updates live Cartographer models without restarting
global-carto-scan-offsets-v1|global-touch-offsets|is_global_touch_offsets|Let the global Cartographer Z-offset editor select Scan or Touch models from the active final-Z mode
material-z-registration-core-v1|macros|is_macros|Register new slicer materials in overrides.cfg and use DEFAULT for their first print on the K2 Plus and Pro
material-z-offsets-editor-v1|material-z-offsets|is_material_z_offsets|The optional Material Z Offsets editor is available
material-z-offsets-start-print-bridge-v2|material-z-offsets|is_material_z_offsets|Material Z Offsets now refreshes and verifies its START_PRINT handoff
material-z-offsets-zero-new-material-v3|material-z-offsets|is_material_z_offsets|Newly discovered materials now start with a zero Z offset instead of inheriting the former 0.050 mm seed
material-z-offsets-fluidd-namespace-bootstrap-v1|material-z-offsets|is_material_z_offsets|Create the Fluidd database namespace when a wiped printer has not initialized it before Material Z Offset layout setup
material-z-offsets-fluidd-post-restart-layout-v2|material-z-offsets|is_material_z_offsets|Reapply and verify persistent Material Z Offset Fluidd grouping after the upgraded macros are active
material-z-offsets-live-save-v4|material-z-offsets|is_material_z_offsets|Saving Material Z offsets now updates live START_PRINT variables without restarting
material-z-offsets-pending-global-discard-v5|material-z-offsets|is_material_z_offsets|Discard staged global Z offset changes after saving Material Z offsets without saving unrelated pending configuration
macros-preserve-carto-surface-wrapper-v1|macros|is_macros|Macro repairs now preserve an installed Cartographer surface-selection wrapper
case-fan-runtime-state-v2|macros|is_macros|The guarded pre-print case-fan release now applies independently of firmware version
case-fan-any-direct-request-v3|macros|is_macros|Pre-print now releases any nonzero direct case-fan request while preserving chamber cooling
cartographer-default-controls-core-v1|cartographer|is_cartographer|Cartographer now installs default calibration controls while named plate selectors remain optional
m191-configurable-settings-v1|macros|is_macros|M191 bed assistance and chamber waiting settings are now configurable
m191-bed-assist-editor-v2|macros|is_macros|M191 settings can now be edited from the Fluidd Bed Assist control
m191-bed-assist-live-save-v3|macros|is_macros|Saving Bed Assist settings now updates live M191 and START_PRINT variables without restarting
axis-twist-stock-restoration-v1|axis-twist-removal|is_axis_twist_removed|Manual Extras removal only; never recommended or included in Apply all. Record hash-matched stock restoration after explicit user confirmation
screws-tilt-probe-aware-points-v1|screws_tilt_adjust|is_screws_tilt|Screws Tilt now positions the active probe near each screw while respecting toolhead boundaries
screws-tilt-configurable-bed-drop-v2|screws_tilt_adjust|is_screws_tilt|Make the final bed drop configurable while retaining the Z travel limit and existing 200 mm default
cartographer-prtouch-cold-boot-registration-v1|cartographer|is_cartographer|Cartographer now reports PR Touch preparation compatibility before Creality checks it during a cold boot
cartographer-prtouch-config-finalization-v2|cartographer|is_cartographer|Cartographer now restores PR Touch preparation compatibility before Klipper exposes its finalized configuration
case-fan-preparation-target-v4|macros|is_macros|Pre-print now releases Creality's direct case-fan request and restores the requested chamber-fan target
chamber-fan-start-print-target-v5|macros|is_macros|START_PRINT now restores the chamber-fan ceiling as soon as the requested chamber temperature is known
case-fan-immediate-start-release-v5|macros|is_macros|START_PRINT now explicitly releases Creality's direct case-fan request immediately after BOX_START_PRINT and rechecks it after nozzle cleaning
case-fan-pre-file-release-v6|macros|is_macros|Creality's pre-file case-fan request is now released before native nozzle-clean homing begins
prtouch-safe-xy-clearance-v1|macros|is_macros|Stock PR Touch now establishes Z30 clearance before the post-recovery XY homing move
prtouch-safe-xy-one-shot-v2|macros|is_macros|Stock PR Touch Z30 clearance now runs only on the first Z home after SAFE_MOVE_Z
prtouch-safe-xy-artificial-gate-v3|macros|is_macros|Stock PR Touch Z30 clearance now runs only after artificial-coordinate SAFE_MOVE_Z recovery
prtouch-safe-xy-cleanup-pass-through-v4|macros|is_macros|Stock PR Touch SAFE_MOVE_Z cleanup acknowledgements now pass through without requiring motion parameters
prtouch-safe-xy-followup-preserve-v5|macros|is_macros|Stock PR Touch safety clearance now remains armed through AI follow-up Z approaches
m141-print-target-preserve-v1|macros|is_macros|Layer-time chamber commands now preserve the configured chamber-fan ceiling during active prints
m141-command-interceptor-v2|macros|is_macros|The chamber-fan target guard now wraps Creality's macro through a compatible Klippy command interceptor
m191-circulation-cycle-v3|macros|is_macros|Bed assist now cycles low and high circulation speeds, actively cools the restored bed, and heat soaks at final print temperatures
m191-circulation-bed-move-wait-v1|macros|is_macros|Finish the physical bed-assist move before starting circulation fans and their timer to avoid premature model-fan RPM warnings
m191-chamber-temperature-report-v1|macros|is_macros|M191 waits now report the exact chamber temperature and requested target
case-fan-deformation-preflight-v7|macros|is_macros|Heated-bed deformation calibration no longer leaves Creality's direct pre-file case-fan request active
case-fan-inherited-output-clear-v8|macros|is_macros|Heated-bed deformation preflight now also clears case-fan output inherited from an already-active chamber controller
case-fan-restore-preflight-target-v9|macros|is_macros|Heated-bed deformation preflight now restores the prior chamber-fan target before clearing the shared fan output
fluidd-release-source-v1|fluidd|is_fluidd|Align Fluidd release metadata with the preserved Rcpilot33 update source
fluidd-stale-update-cache-v2|fluidd|is_fluidd|Clear the previous Fluidd repository's cached release and download URL before checking Rcpilot33/fluidd
fluidd-consolidated-device-cards-v3|fluidd|is_fluidd|Install consolidated Fluidd settings dialogs and the local K2 fan/CFS bridge
fluidd-web-root-permissions-v4|fluidd|is_fluidd|Restore nginx access to the installed Fluidd directory and verify the web page loads
fluidd-native-status-deltas-v5|fluidd|is_fluidd|Correct live card notifications, retain unchanged native fan readings and decode K2 filament colors
fluidd-cfs-humidity-footer-v6|fluidd|is_fluidd|Update Fluidd to show humidity once per CFS unit in the card's lower-right corner
fluidd-k2-right-column-default-v7|fluidd|is_fluidd|Update Fluidd factory defaults to place K2 Fans and K2 Filament / CFS below Console in the right column
fluidd-test-updater-isolation-v8|fluidd|is_fluidd|Keep the stable Fluidd web updater from replacing the pinned test UI through Update All
fluidd-stable-consolidated-release-v9|fluidd|is_fluidd|Use stable consolidated Fluidd, refresh the K2 bridge and restore normal Fluidd web updates
fluidd-stable-build-verification-v10|fluidd|is_fluidd|Replace remaining Fluidd test builds with stable releases, including printers that completed the earlier stable migration
fluidd-filament-bridge-v11|fluidd|is_fluidd|Upgrade Fluidd and the K2 bridge for manual filament assignments, RFID scans and spool selection checks
fluidd-bridge-notifications-v12|fluidd|is_fluidd|Reduce Moonraker CPU use by skipping fan and filament notifications when no WebSocket clients are connected
fluidd-bridge-on-demand-v13|fluidd|is_fluidd|Stop idle K2 fan and filament polling and request only supported CFS fields while viewing
chamber-fan-output-resync-v1|macros|is_macros|Resynchronize the chamber thermostat output after releasing Creality's direct case-fan request
nozzle-camera-reactor-v1|nozzle-camera|is_nozzle_camera|Refresh the factory camera commands so streaming and automatic shutoff can run during printing
nozzle-camera-shutoff-v2|nozzle-camera|is_nozzle_camera|Run the ten-minute factory camera shutoff even while print preparation is busy
3do-camera-print-video-v1|3do-camera|is_3do_camera_controls|Add Manual and Auto video controls for the installed 3DO nozzle camera
3do-camera-klipper-stats-v2|3do-camera|is_3do_camera_controls|Reload the 3DO video module to restore Klipper CPU, system load and memory readings
3do-camera-ustreamer-v3|3do-camera|is_3do_camera_controls|Move nozzle video to a dedicated OpenWrt µStreamer service and update its Fluidd stream URL
3do-camera-control-defaults-v1|3do-camera|is_3do_camera_controls|Add Reset to Defaults and reload the numeric 3DO camera controls with usable button defaults
nozzle-camera-jimmyv-removal-v1|nozzle-camera-mount-compatibility|is_nozzle_camera_mount_compatible|Remove the managed stock nozzle-camera stream from JimmyV mounts without switching off shared USB power
nozzle-usb-cartographer-protection-v1|nozzle-usb-cartographer|is_nozzle_usb_cartographer|Refresh opted-in nozzle-camera AI and USB power protection without changing the selected wiring mode
nozzle-usb-cartographer-boot-dependencies-v2|nozzle-usb-cartographer|is_nozzle_usb_cartographer|Order nozzle USB power after factory GPIO initialization and block Klipper startup until Cartographer USB is detected
EOF
    if [ "${K2_PRINTER_MODEL:-}" = F008 ]; then
        cat <<'EOF'
k2-plus-memory-management-v1|memory-management|is_memory_management|Refresh installed log batching and guarded idle maintenance while keeping the selected clear modes
k2-plus-reporting-photos-v1|reporting-photos|is_reporting_photos_blocked|Verify photo blocking on opted-in K2 Plus installations without changing cloud access
k2-plus-memory-print-clear-v2|memory-management|is_memory_management|Add optional 15-minute cache clearing during prints to installed memory management. Defaults to off and keeps existing settings
k2-plus-memory-idle-clear-v3|memory-management|is_memory_management|Shorten the idle clear interval from 30 to 15 minutes and verify the running timer after a protected restart. Keep all clear settings
k2-plus-memory-firmware-clear-v4|memory-management|is_memory_management|Apply the existing restart clear setting to standard firmware restarts and verify the updated memory worker
k2-plus-memory-restart-handoff-v5|memory-management|is_memory_management|Keep a pending firmware restart clear across a Klippy process reload and verify the running worker. Preserve all clear settings
k2-plus-memory-allocation-stalls-v6|memory-management|is_memory_management|Refresh the installed memory helper for allocation stall statistics and verify the worker after a protected restart. Preserve all clear settings
k2-plus-memory-status-clock-v7|memory-management|is_memory_management|Compare print status in Klipper's clock and show rate-limited deferral reasons in maintenance history. Preserve all clear settings
k2-plus-memory-restart-only-v8|memory-management|is_memory_management|Keep the restart clearing preference and replace log batching and scheduled clears with a verified firmware restart hook
stock-chamber-camera-continuous-v1|stock-chamber-camera|is_stock_chamber_camera|Refresh the installed chamber pacing package and preserve continuous mode selection
stock-chamber-camera-recovery-v1|stock-chamber-camera|is_stock_chamber_camera|Recover late WebRTC duplicates and retain chamber camera startup errors
stock-chamber-camera-arm-stat-v1|stock-chamber-camera|is_stock_chamber_camera|Correct the ARM frame file check and test the adapter before releasing stock video
stock-chamber-camera-timing-v1|stock-chamber-camera|is_stock_chamber_camera|Handle isolated frame delays and verify listener ownership across stock camera startup
stock-chamber-camera-boundary-v1|stock-chamber-camera|is_stock_chamber_camera|Confirm chamber frame boundaries after empty USB headers
stock-chamber-camera-queue-v1|stock-chamber-camera|is_stock_chamber_camera|Account for elapsed frame time during chamber camera queue checks
stock-chamber-camera-boot-v1|stock-chamber-camera|is_stock_chamber_camera|Wait for UDISK before starting the installed chamber camera service at boot
stock-chamber-camera-process-scan-v1|stock-chamber-camera|is_stock_chamber_camera|Retry transient process permission errors during chamber camera ownership checks
stock-chamber-camera-webrtc-start-v1|stock-chamber-camera|is_stock_chamber_camera|Handle overlapping firmware and camera service WebRTC launches during startup
stock-chamber-camera-catchup-v1|stock-chamber-camera|is_stock_chamber_camera|Allow two consecutive camera frames to catch up after an isolated late read
stock-chamber-camera-cadence-v1|stock-chamber-camera|is_stock_chamber_camera|Keep chamber camera reads on schedule through brief printer delays and report timing in camera diagnostics
stock-chamber-camera-early-read-v1|stock-chamber-camera|is_stock_chamber_camera|Check for the next chamber frame promptly after reading a queued frame early
stock-chamber-camera-boot-viewers-v1|stock-chamber-camera|is_stock_chamber_camera|Allow automatic chamber camera startup with dashboards or live viewers open. Video may briefly disconnect
stock-chamber-camera-boot-ports-v1|stock-chamber-camera|is_stock_chamber_camera|Allow additional WebRTC listening ports during automatic startup while verifying the camera service on TCP 8000
stock-chamber-camera-timing-retry-v1|stock-chamber-camera|is_stock_chamber_camera|Confirm early frame pairs and retry pacing once after verified stock recovery, even during printing or live viewing
stock-chamber-camera-early-gap-recovery-v1|stock-chamber-camera|is_stock_chamber_camera|Recognize recovery after early camera reads and allow viewers to reconnect during a verified timing retry
stock-chamber-camera-clock-baseline-v1|stock-chamber-camera|is_stock_chamber_camera|Check recovery against the camera timing before a delay and verify the queue after an isolated late read
stock-chamber-camera-hybrid-v1|stock-chamber-camera|is_stock_chamber_camera|Use hybrid chamber camera pacing and verify queued frames after every delivery. Video may briefly restart
stock-chamber-camera-save-config-v1|stock-chamber-camera|is_stock_chamber_camera|Resume chamber pacing after protected SAVE_CONFIG once Klipper and the motors are ready. Video may briefly restart
stock-chamber-camera-queue-diagnostics-v1|stock-chamber-camera|is_stock_chamber_camera|Report whether more camera data or a late idle header stopped pacing after two queued frames. Video may briefly restart
stock-chamber-camera-mapped-usb-v1|stock-chamber-camera|is_stock_chamber_camera|Reuse USB and frame buffers for chamber camera pacing. Video may briefly restart
stock-chamber-camera-bounded-queue-v1|stock-chamber-camera|is_stock_chamber_camera|Handle late idle headers and short three-frame camera queues. Video may briefly restart
stock-chamber-camera-restart-recovery-v1|stock-chamber-camera|is_stock_chamber_camera|Recover chamber video after WebRTC restarts during camera handoff and resume pacing after protected Klipper updates. Video may briefly restart
stock-chamber-camera-single-payload-v1|stock-chamber-camera|is_stock_chamber_camera|Keep chamber pacing active when a complete queued frame fits in one USB payload. Video may briefly restart
stock-chamber-camera-viewer-recovery-v1|stock-chamber-camera|is_stock_chamber_camera|Resume chamber pacing after a frame timeout and reconnect live viewers. Camera sessions may briefly disconnect
stock-chamber-camera-stock-repair-v1|stock-chamber-camera|is_stock_chamber_camera|Recover stale chamber camera processes and retry pacing with viewers or manual heating active. Video may reconnect
stock-chamber-camera-rebind-listeners-v1|stock-chamber-camera|is_stock_chamber_camera|Verify WebRTC listeners from the original USB reconnect after the stock camera process restarts. Video may reconnect
EOF
    fi
    if [ "${K2_PRINTER_MODEL:-}" = F021 ]; then
        cat <<'EOF'
k2-standard-single-z-fan-v1|macros|is_macros|Use single-Z startup, fan-only chamber control and 260 mm handoff on K2 Standard
k2-standard-fixed-purge-v1|macros|is_macros|Add the K2 Standard fixed purge at the allowed front Y limit. Copy the updated fixed-purge slicer template and reslice.
k2-standard-cancel-front-limit-v1|start-print-fast-stop|is_start_print_fast_stop|Recover cancel coordinates in place on K2 Standard mounts where Y0 is outside travel
k2-standard-screw-points-v1|screws_tilt_adjust|is_screws_tilt|Use K2 Standard screw sampling points without dual-Z tilt
k2-standard-screw-points-v2|screws_tilt_adjust|is_screws_tilt|Reload SCREWS_TILT_CALCULATE with measured K2 Standard screw centers at X17 and X248, Y49 and Y219
k2-standard-carto-center-v1|cartographer|is_cartographer|Install the K2 Standard 130,130 Cartographer reference and optical homing. Verify the mount and recalibrate before use.
EOF
    fi
    if [ "${K2_PRINTER_MODEL:-}" = F012 ]; then
        cat <<'EOF'
k2-pro-r3men-bed-beta-v1|r3men-bed|is_r3men_bed|Apply the Pro beta 4157.62 thermistor profile to an installed R3MEN bed
screws-tilt-pro-home-before-probing-v1|screws_tilt_adjust|is_screws_tilt|Load the K2 Pro screw positions and home before probing when any axis is unhomed
k2-pro-native-print-macros-v1|macros|is_macros|Use the F012 stock-probe print preparation, chamber limits and single-Z mesh routine
k2-pro-stock-probe-count-v1|macros|is_macros|Add editable 19x19 stock probe count to Pro overrides if missing. Recalibrate and save the default mesh after a grid change.
k2-pro-stock-start-messages-v1|macros|is_macros|Show K2 Pro stock-probe print preparation, mesh lookup and loading, and startup completion
k2-pro-shared-start-print-v1|macros|is_macros|Refresh K2 Pro startup and Fast Stop for the installed probe
k2-pro-carto-optical-home-v1|cartographer|is_cartographer|Home Z directly with Cartographer during ordinary K2 Pro homing and honor factory optical calibration requests
EOF
    fi
}
