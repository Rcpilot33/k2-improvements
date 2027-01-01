# Fluidd

Installs the K2-compatible Fluidd build used by this project. It replaces the
older factory web interface, enables the K2 camera integration, registers
Fluidd with Moonraker's update manager, and restarts the web services.

Updated Moonraker must be installed first. Fluidd must provide native settings API 1, legacy overlay marker
8 with Unix line endings, and device-cards API 1. Older releases are rejected before replacing any UI.

Bed Assist, Global Carto Scan/Touch, Global No-Carto and Material Z-offset dialogs
now ship in the Fluidd source and release ZIP. The former overlay installer only
checks capabilities. Its old ZIP, source patch and bundle builder are retired.

The core installer also installs the managed `k2_device` Moonraker component and
adds `[include k2_device.conf]`. It connects only to `ws://127.0.0.1:9999` on the
printer. Fluidd uses Moonraker's authenticated WebSocket for status and commands;
no browser-side native port, cross-origin permission, or external daemon is needed.
The one managed component file is excluded locally from Moonraker's Git status,
so normal Moonraker source checks and updates remain usable. K2-improvements owns
bridge updates; Fluidd releases own the cards and settings dialogs.

Existing printers receive migration `fluidd-consolidated-device-cards-v3` through
the installer updater. It installs the combined Fluidd release if needed, updates
the bridge, and participates in the updater's Moonraker restart. Later UI-only
updates continue through Fluidd's existing Moonraker web updater.

With `fluidd-bridge-on-demand-v13`, the first Fluidd K2 status request opens
the native connection. Multiple dashboards share it. Closing the last dashboard
clears cached readings and closes the connection, even if other Moonraker
clients are connected. A direct HTTP status check keeps the bridge awake for
ten seconds after the last check. Commands require fresh readings.

While connected, the bridge requests only `boxsInfo` and `boxConfig` every
three seconds. Creality sends fan speeds, printer state, feed state and the
filament detector on connection and as they change. Requesting those six
fields explicitly caused repeated unsupported-key warnings on K2 Plus.
Printers that completed `fluidd-bridge-notifications-v12` receive the new
bridge through the Fluidd action below. The updater checks the live bridge
version after restarting Moonraker.

## Update Fluidd from the installer

**A Fluidd web update replaces the dashboard files only.** On a v1.37.6
installation, the previous bridge continues to provide fan controls, spool
details, Load and Unload. The new card hides RFID scanning and manual editing
until the bridge supports them. Selection checks on the printer require the
new bridge too. Without a bridge, Fluidd hides the K2 Fans and Filament cards.

For the complete upgrade, update K2 Improvements and apply its pending Fluidd
action while the printer is idle. This also works if you updated the dashboard
first. No factory reset or separate package installation is needed.

Select **6. Update installer / apply updates** and then **1. Update and review
required actions**. If the installer is already current, use **2. Review pending
update actions**. Choose **Fluidd settings dialogs and K2 device cards**.
The maintenance/reinstall entry uses the same Fluidd core installer.
No manual ZIP transfer is required.

The installer downloads the pinned release of `Rcpilot33/fluidd` and verifies
the ZIP checksum, version and required capabilities before replacing the UI.
The update action keeps a compatible stable UI at or above the required
version while refreshing the bridge. It also keeps a newer K2 revision such
as `v1.39.0-k2.3` when the release metadata matches and all three capability
markers are present and compatible. This lets OTA recovery restore the bridge
and updater after a firmware change. New installs still use the pinned stable
ZIP. An automatic install refuses to downgrade a newer UI. Dashboard layouts
and settings stored in Moonraker stay in place.

Migration `fluidd-stable-consolidated-release-v9` also covers printers that
completed the earlier test migrations. It restores the normal Fluidd web updater,
so future stable ZIP releases appear in Fluidd's software-update list.

Migration `fluidd-stable-build-verification-v10` also checks release metadata so
printers that completed v9 while still running a test UI receive the stable
release. Compatible stable installations keep their UI. Apply-all updates run
Fluidd after Moonraker and before the macros and Z-offset settings installers.

Migration `fluidd-filament-bridge-v11` updates the bridge even on printers
that completed v10. It replaces older dashboards and v1.38.3 release candidates
with stable v1.38.3. If a compatible stable dashboard is already installed,
the action keeps it and refreshes the bridge.

For maintainers, `stable-release.txt` lists the download tag, minimum compatible
version and published ZIP SHA256, in that order. Both versions are currently
v1.38.3. Use only verified stable release assets.

### Optional local ZIP installation

If you already have a compatible Fluidd ZIP, transfer it to the printer and
run the following command from this repository while the printer is idle.

```sh
sh features/fluidd/install.sh --archive /absolute/path/fluidd.zip --nocam
```

This installs the bridge, backs up the previous UI once as
`~/fluidd.before-k2-cards`, activates the validated build and restarts nginx and
Moonraker. A factory UI stored directly in `/usr/share/fluidd` is retained as
`/usr/share/fluidd.before-k2-cards`. Refresh the browser afterward. The normal
Fluidd web updater remains enabled for stable releases.

Verify each fan against the touchscreen, CFS colors/materials and external spool,
slot removal/reconnection, Feed/Retract while idle, and disabled controls while
printing, paused or disconnected. Native commands report **sent**, not completed.
Hardware movement and firmware-specific acceptance still require printer testing.
With v1.38.3 and its matching bridge, the eye opens read-only RFID details and the
pencil edits manual assignments. Reset clears the form and Save applies the
change. Confirming an RFID rescan can move filament. Auto-refill is read-only.
Load and Unload include the selected slot revision with the updated bridge,
so a changed assignment requires selecting the spool again. A web UI update
alone does not update the Moonraker bridge.

If activation fails, the installer restores the immediately preceding UI,
bridge and managed configuration files. It attempts to restart nginx and
Moonraker if it switched the UI. The first backup remains separate.

For manual rollback, stop nginx, move the test UI aside, restore the saved UI directory
to its original path, and start nginx again. Remove only `[include k2_device.conf]`
from `moonraker.conf` and restart Moonraker to disable the bridge. Keep the saved
UI until printer testing is complete.

The installer updater can repair Fluidd's Moonraker update source without
replacing the installed UI. Its one-time cache reset briefly starts Moonraker
without the Fluidd updater, restoring the updater configuration before a second
restart. This clears remote release and download data left from a previous
repository. Verify the displayed release comes from `Rcpilot33/fluidd` before
using Moonraker's Fluidd Update button.
